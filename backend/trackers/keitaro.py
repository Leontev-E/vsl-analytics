"""Built-in Keitaro Admin API v1 adapter (stdlib only)."""
import json
import urllib.request

from .base import TrackerAdapter

API_TIMEOUT = 30
MAX_PAYLOAD_BYTES = 64 * 1024 * 1024
MAX_OFFERS = 200000
REPORT_MEASURES = [
    'clicks', 'campaign_unique_clicks', 'conversions', 'leads',
    'sales', 'rejected', 'revenue', 'cost', 'profit',
]


def _admin_post(creds, path, body, timeout=8, bound=1024 * 1024):
    url, key = creds
    req = urllib.request.Request(
        url.rstrip('/') + path,
        data=json.dumps(body).encode('utf-8'),
        method='POST',
        headers={
            'Api-Key': key,
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read(bound + 1)
    if len(raw) > bound:
        raise ValueError('report exceeds bound')
    return json.loads(raw.decode('utf-8'))


class KeitaroAdapter(TrackerAdapter):
    """Keitaro Admin API v1 implementation."""

    name = 'Keitaro'

    def _range(self, start, end):
        return {
            'from': start + ' 00:00:00',
            'to': end + ' 23:59:59',
            'timezone': self.timezone,
        }

    def fetch_offers(self, creds, timeout=API_TIMEOUT):
        url, key = creds
        endpoint = url.rstrip('/') + '/admin_api/v1/offers'
        req = urllib.request.Request(
            endpoint,
            headers={'Api-Key': key, 'Accept': 'application/json'},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read(MAX_PAYLOAD_BYTES + 1)
        if len(raw) > MAX_PAYLOAD_BYTES:
            raise ValueError('payload exceeds bound')
        data = json.loads(raw.decode('utf-8'))
        if isinstance(data, dict) and isinstance(data.get('offers'), list):
            data = data['offers']
        if not isinstance(data, list):
            raise ValueError('unexpected payload shape')
        if not data:
            raise ValueError('empty offers payload')
        if len(data) > MAX_OFFERS:
            raise ValueError('offers count exceeds bound')
        return data

    def fetch_traffic(self, creds, offer_id, start, end):
        return _admin_post(
            creds,
            '/admin_api/v1/report/build',
            {
                'range': self._range(start, end),
                'dimensions': ['offer_id', 'day'],
                'measures': REPORT_MEASURES,
                'filters': [{'name': 'offer_id', 'operator': 'IN_LIST', 'expression': [offer_id]}],
                'sort': [{'name': 'day', 'order': 'ASC'}],
                'limit': 100,
            },
            timeout=5,
        )

    def fetch_catalog_traffic(self, creds, offer_ids, start, end):
        return _admin_post(
            creds,
            '/admin_api/v1/report/build',
            {
                'range': self._range(start, end),
                'dimensions': ['offer_id'],
                'measures': ['clicks', 'conversions', 'sales', 'rejected'],
                'filters': [{'name': 'offer_id', 'operator': 'IN_LIST', 'expression': list(offer_ids)}],
                'limit': max(100, len(offer_ids)),
            },
            timeout=8,
            bound=4 * 1024 * 1024,
        )

    def fetch_conversions(self, creds, offer_id, start, end, limit):
        return _admin_post(
            creds,
            '/admin_api/v1/conversions/log',
            {
                'range': self._range(start, end),
                'columns': ['sub_id', 'status'],
                'filters': [{'name': 'offer_id', 'operator': 'EQUALS', 'expression': offer_id}],
                'limit': limit,
            },
            timeout=10,
            bound=8 * 1024 * 1024,
        )
