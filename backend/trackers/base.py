"""Tracker adapter contract for VSL Funnel Analytics.

Any performance tracker (Keitaro, Binom, RedTrack, Voluum, BeMob, or an
in-house BI database) can be connected either by:
1. Using the built-in Universal S2S Postback endpoint (/api/postback), or
2. Implementing this TrackerAdapter interface and passing --tracker module:Class
   to tools/catalog_sync.py.
"""


class TrackerAdapter:
    """Base contract for tracker catalog & stats synchronization."""

    name = 'Tracker'

    def __init__(self, timezone='Europe/Moscow'):
        self.timezone = timezone

    def fetch_offers(self, creds):
        """Return list of offer dicts:
        [{'id': int, 'name': str, 'state': 'active', 'offer_type': 'local',
          'local_path': '/lander/<folder>/index.php', 'action_options': {'folder': '<folder>'}}]
        """
        raise NotImplementedError

    def fetch_traffic(self, creds, offer_id, start, end):
        """Return daily traffic report dict for one offer:
        {'rows': [{'offer_id': offer_id, 'day': 'YYYY-MM-DD', 'clicks': int,
                   'campaign_unique_clicks': int, 'conversions': int,
                   'leads': int, 'sales': int, 'rejected': int,
                   'revenue': float, 'cost': float, 'profit': float}]}
        """
        raise NotImplementedError

    def fetch_catalog_traffic(self, creds, offer_ids, start, end):
        """Return aggregated traffic per offer_id:
        {'rows': [{'offer_id': id, 'clicks': int, 'conversions': int,
                   'sales': int, 'rejected': int}]}
        """
        raise NotImplementedError

    def fetch_conversions(self, creds, offer_id, start, end, limit):
        """Return click-linked conversion statuses for watch-depth attribution:
        {'rows': [{'sub_id': str, 'status': 'lead'|'sale'|'rejected'}], 'total': int}
        """
        raise NotImplementedError
