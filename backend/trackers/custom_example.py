"""Reference custom tracker adapter template (Binom / RedTrack / Voluum / BeMob).

Copy this module, implement the HTTP calls for your tracker's API, and start
tools/catalog_sync.py with:
  --tracker trackers.my_tracker:MyTrackerAdapter

Note: For most trackers (Binom, RedTrack, Voluum, BeMob, AdsBridge), you do NOT
even need a Python adapter if you configure S2S Postbacks to /_vsl/api/postback
and embed web/embed.js or include.php on your landing pages.
"""
import json
import urllib.request

from .base import TrackerAdapter


class CustomTrackerExample(TrackerAdapter):
    """Annotated skeleton for integrating a custom tracker REST API."""

    name = 'CustomTracker'

    def _get(self, creds, path):
        url, key = creds
        req = urllib.request.Request(
            url.rstrip('/') + path,
            headers={'Authorization': 'Bearer ' + key, 'Accept': 'application/json'},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read(8 * 1024 * 1024).decode('utf-8'))

    def fetch_offers(self, creds):
        # Map your tracker's offer records to the canonical catalog shape:
        # [{'id': int, 'name': str, 'state': 'active', 'offer_type': 'local',
        #   'local_path': '/lander/<folder>/index.php',
        #   'action_options': {'folder': '<folder>'}}]
        raise NotImplementedError('Implement fetch_offers for your tracker API')

    def fetch_traffic(self, creds, offer_id, start, end):
        # Return {'rows': [{'offer_id': offer_id, 'day': 'YYYY-MM-DD', 'clicks': int, ...}]}
        raise NotImplementedError('Implement fetch_traffic for your tracker API')

    def fetch_catalog_traffic(self, creds, offer_ids, start, end):
        # Return {'rows': [{'offer_id': id, 'clicks': int, 'conversions': int, 'sales': int, 'rejected': int}]}
        raise NotImplementedError('Implement fetch_catalog_traffic for your tracker API')

    def fetch_conversions(self, creds, offer_id, start, end, limit):
        # Return {'rows': [{'sub_id': '<click_id>', 'status': 'lead'|'sale'|'rejected'}], 'total': int}
        raise NotImplementedError('Implement fetch_conversions for your tracker API')
