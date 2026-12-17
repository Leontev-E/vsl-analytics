"""Private Unix broker owned by the existing root catalog daemon (Python 3.9).

The collector imports only broker_request. Credentials and network operations
belong to a root-only callback; no credential is sent through this protocol.
"""
import collections
import datetime
import errno
import json
import math
import os
import pathlib
import queue
import re
import socket
import stat
import threading
import time

import catalog

MAX_REQUEST = 8192
MAX_RESPONSE = 2 * 1024 * 1024
TRAFFIC_TTL = 30
CATALOG_TTL = 60
CONVERSIONS_TTL = 60
MEASURES = ('unique_clicks', 'conversions', 'leads', 'sales', 'rejected', 'revenue', 'cost', 'profit')
SUB_ID_RE = re.compile(r'[A-Za-z0-9._-]{1,64}')
STATUS_CODE = {'sale': 's', 'lead': 'l', 'rejected': 'r'}


def _unavailable(traffic=False, now=None):
    if traffic == 'list':
        return {'status': 'unavailable', 'generated_at': int(time.time() if now is None else now), 'source': 'Keitaro'}
    if traffic:
        return {'status': 'unavailable', 'clicks': None,
                'generated_at': int(time.time() if now is None else now), 'source': 'Keitaro'}
    return {'status': 'unavailable', 'last_sync': None}


def _encode(payload):
    return json.dumps(payload, separators=(',', ':'), allow_nan=False).encode('utf-8') + b'\n'


def broker_request(path, payload, timeout=.3):
    """One bounded JSON line roundtrip; transport/protocol failure is explicit."""
    op = payload.get('op') if isinstance(payload, dict) else None
    fallback = _unavailable('list' if op in ('catalog_traffic', 'conversions') else op == 'traffic')
    try:
        raw = _encode(payload)
        if len(raw) > MAX_REQUEST:
            return fallback
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(str(path))
            conn.sendall(raw)
            reply = bytearray()
            while b'\n' not in reply and len(reply) <= MAX_RESPONSE:
                chunk = conn.recv(min(4096, MAX_RESPONSE + 1 - len(reply)))
                if not chunk:
                    break
                reply.extend(chunk)
        if len(reply) > MAX_RESPONSE or not reply.endswith(b'\n'):
            return fallback
        result = json.loads(reply.decode('utf-8'))
        if not isinstance(result, dict) or result.get('status') not in ('ready', 'pending', 'unavailable'):
            return fallback
        return result
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return fallback


def _folder(value):
    return (isinstance(value, str) and value not in ('.', '..')
            and catalog.FOLDER_RE.fullmatch(value) is not None)


def _dates(start, end):
    if not all(isinstance(value, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', value)
               for value in (start, end)):
        return False
    try:
        return datetime.date.fromisoformat(start) <= datetime.date.fromisoformat(end)
    except ValueError:
        return False


def _count(value):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < 0 or int(value) != value or value > 2 ** 63 - 1):
        raise ValueError('invalid count')
    return int(value)


def _money(value):
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e12:
        return None
    return round(float(value), 2)


def _traffic(payload, offer_id):
    """Exact offer report, optionally one row per MSK day.

    Never add a missing measure, a totals field, or another offer into a
    false zero: clicks are mandatory per row, other measures are optional.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get('rows'), list):
        raise ValueError('invalid report shape')
    rows = payload['rows']
    out = {'clicks': 0}
    out.update({key: None for key in MEASURES})
    daily, days = [], set()
    if len(rows) > 400:
        raise ValueError('invalid report rows')
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid report rows')
        if 'offer_id' in row and str(row['offer_id']) != str(offer_id):
            raise ValueError('wrong report identity')
        day = row.get('day')
        if day is None and len(rows) != 1:
            raise ValueError('invalid report rows')
        if day is not None and (not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or day in days):
            raise ValueError('invalid report day')
        clicks = _count(row.get('clicks'))
        out['clicks'] += clicks
        point = {'date': day, 'clicks': clicks}
        for key in MEASURES:
            source = 'campaign_unique_clicks' if key == 'unique_clicks' else key
            if source not in row:
                continue
            value = _money(row[source]) if key in ('revenue', 'cost', 'profit') else _count(row[source])
            if value is not None:
                out[key] = round((out[key] or 0) + value, 2) if isinstance(value, float) else (out[key] or 0) + value
            if key in ('conversions', 'sales', 'rejected', 'revenue', 'cost'):
                point[key] = value
        if day is not None:
            days.add(day)
            daily.append(point)
    out['daily'] = sorted(daily, key=lambda item: item['date'])
    return out


def _clicks(payload, offer_id):
    return _traffic(payload, offer_id)['clicks']


def _catalog(payload, ids):
    """{offer_id: {clicks, conversions, sales, rejected}} for registry IDs only."""
    if not isinstance(payload, dict) or not isinstance(payload.get('rows'), list):
        raise ValueError('invalid report shape')
    allowed = {str(value) for value in ids}
    out = {}
    for row in payload['rows']:
        if not isinstance(row, dict) or str(row.get('offer_id')) not in allowed or str(row.get('offer_id')) in out:
            raise ValueError('invalid report rows')
        out[str(row['offer_id'])] = {key: _count(row[key]) if key in row else None
                                     for key in ('clicks', 'conversions', 'sales', 'rejected')}
        if out[str(row['offer_id'])]['clicks'] is None:
            raise ValueError('invalid clicks')
    return out


def _conversions(payload, limit):
    if not isinstance(payload, dict) or not isinstance(payload.get('rows'), list):
        raise ValueError('invalid conversions shape')
    items = []
    for row in payload['rows'][:limit]:
        if not isinstance(row, dict):
            raise ValueError('invalid conversion row')
        sub_id, status = row.get('sub_id'), row.get('status')
        if isinstance(sub_id, str) and SUB_ID_RE.fullmatch(sub_id):
            items.append([sub_id, STATUS_CODE.get(status, 'o')])
    total = payload.get('total')
    return {'items': items, 'truncated': len(payload['rows']) >= limit or (type(total) is int and total > len(payload['rows']))}


class CatalogBroker:
    CONVERSION_LIMIT = 20000

    def __init__(self, traffic_fetch, refresh_callback, now=time.time, catalog_fetch=None, conversions_fetch=None, source='Keitaro'):
        self.fetch = traffic_fetch
        self.catalog_fetch = catalog_fetch
        self.conversions_fetch = conversions_fetch
        self.refresh_callback = refresh_callback
        self.source = source or 'Tracker'
        self.now = now
        self.lock = threading.RLock()
        self.registry = {}
        self.last_sync = None
        self.sync_status = 'pending'
        self.cache = collections.OrderedDict()
        self.pending = set()
        self.queue = queue.Queue(maxsize=16)
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._worker, name='vsl-traffic', daemon=True)
        self.worker.start()

    def set_registry(self, registry, last_sync):
        with self.lock:
            self.registry = dict(registry)
            self.last_sync = last_sync
            self.sync_status = 'ready'

    def sync_failed(self):
        with self.lock:
            self.sync_status = 'unavailable'

    def handle(self, request):
        if not isinstance(request, dict):
            return _unavailable()
        op = request.get('op', request.get('action'))
        if op == 'status':
            with self.lock:
                return {'status': self.sync_status, 'last_sync': self.last_sync}
        if op == 'refresh':
            folder = request.get('folder')
            if folder is not None and not _folder(folder):
                return _unavailable()
            with self.lock:
                self.sync_status = 'pending'
                last_sync = self.last_sync
                self.refresh_callback(folder)
            return {'status': 'pending', 'last_sync': last_sync}
        if op == 'catalog_traffic':
            start, end = request.get('from'), request.get('to')
            now = self.now()
            with self.lock:
                if not self.registry and self.sync_status == 'pending':
                    return {'status': 'pending', 'generated_at': int(now), 'source': self.source}
            if self.catalog_fetch is None or not _dates(start, end):
                return _unavailable('list', now)
            with self.lock:
                ids = tuple(sorted(e['offer_id'] for e in self.registry.values()
                                   if isinstance(e, dict) and type(e.get('offer_id')) is int and e['offer_id'] > 0))
                if not ids:
                    return {'status': 'ready', 'offers': {}, 'generated_at': int(now), 'source': self.source}
                return self._lookup(('catalog', ids, start, end), CATALOG_TTL, now,
                                    {'status': 'pending', 'generated_at': int(now), 'source': self.source}, 'list')
        if op not in ('traffic', 'conversions'):
            return _unavailable()
        with self.lock:
            starting = not self.registry and self.sync_status == 'pending'
        if starting:  # first metadata pull after a restart is not an outage
            return {'status': 'pending', 'clicks': None, 'generated_at': int(self.now()), 'source': self.source}
        kind = 'list' if op == 'conversions' else True
        offer, start, end = request.get('offer'), request.get('from'), request.get('to')
        now = self.now()
        if not _folder(offer) or not _dates(start, end) or (op == 'conversions' and self.conversions_fetch is None):
            return _unavailable(kind, now)
        with self.lock:
            entry = self.registry.get(offer)
            oid = entry.get('offer_id') if isinstance(entry, dict) else None
            if type(oid) is not int or oid <= 0:
                return _unavailable(kind, now)
            if op == 'conversions':
                return self._lookup(('conversions', offer, oid, start, end), CONVERSIONS_TTL, now,
                                    {'status': 'pending', 'generated_at': int(now), 'source': self.source}, 'list')
            return self._lookup((offer, oid, start, end), TRAFFIC_TTL, now,
                                {'status': 'pending', 'clicks': None, 'generated_at': int(now), 'source': self.source}, True)

    def _lookup(self, key, ttl, now, pending, kind):
        cached = self.cache.get(key)
        if cached and now - cached[0] < ttl:
            self.cache.move_to_end(key)
            return dict(cached[1])
        if key not in self.pending:
            try:
                self.queue.put_nowait(key)
            except queue.Full:
                return _unavailable(kind, now)
            self.pending.add(key)
        return pending

    def _run(self, key):
        if key[0] == 'catalog':
            _, ids, start, end = key
            by_id = _catalog(self.catalog_fetch(list(ids), start, end), ids)
            with self.lock:
                folders = {str(e.get('offer_id')): folder for folder, e in self.registry.items() if isinstance(e, dict)}
            return {'status': 'ready', 'offers': {folders[i]: value for i, value in by_id.items() if i in folders},
                    'generated_at': int(self.now()), 'source': self.source}
        if key[0] == 'conversions':
            _, offer, oid, start, end = key
            reply = _conversions(self.conversions_fetch(oid, start, end, self.CONVERSION_LIMIT), self.CONVERSION_LIMIT)
            reply.update(status='ready', generated_at=int(self.now()), source=self.source)
            return reply
        offer, oid, start, end = key
        reply = _traffic(self.fetch(oid, start, end), oid)
        reply.update(status='ready', generated_at=int(self.now()), source=self.source)
        return reply

    def _owner_matches(self, key):
        if key[0] == 'catalog':
            return True
        offer, oid = (key[1], key[2]) if key[0] == 'conversions' else (key[0], key[1])
        return self.registry.get(offer, {}).get('offer_id') == oid

    def _worker(self):
        while not self.stop.is_set():
            try:
                key = self.queue.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                reply = self._run(key)
            except Exception:
                # Exception strings can contain API keys/URLs/bodies. This
                # intentionally logs no exception material from the API path.
                reply = _unavailable('list' if key[0] in ('catalog', 'conversions') else True, self.now())
            with self.lock:
                self.pending.discard(key)
                if self._owner_matches(key):
                    self.cache[key] = (self.now(), reply)
                    self.cache.move_to_end(key)
                    while len(self.cache) > 256:
                        self.cache.popitem(last=False)
            self.queue.task_done()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=5.5)


class UnixBrokerServer:
    """A single bounded request handler; API work is never done on this thread."""
    def __init__(self, path, broker):
        self.path = pathlib.Path(path)
        self.broker = broker
        self.stop = threading.Event()
        self.sock = None
        self.thread = None
        self.identity = None

    def start(self):
        if not catalog._nonsymlink_dir(self.path.parent):
            raise ValueError('unsafe socket parent')
        try:
            previous = os.lstat(self.path)
        except FileNotFoundError:
            previous = None
        if previous is not None:
            if not stat.S_ISSOCK(previous.st_mode) or previous.st_uid != getattr(os, 'geteuid', lambda: previous.st_uid)():
                raise ValueError('unsafe socket leaf')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(.2)
                try:
                    probe.connect(str(self.path))
                except OSError as exc:
                    if exc.errno not in (errno.ECONNREFUSED, errno.ENOENT):
                        raise RuntimeError('catalog socket may still be active') from None
                else:
                    raise RuntimeError('catalog socket already active')
            self.path.unlink()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.sock.bind(str(self.path))
            self.identity = os.lstat(self.path)
            if os.name == 'posix' and os.geteuid() == 0:
                import grp
                os.chown(self.path, 0, grp.getgrnam('keitaro-vsl').gr_gid)
            os.chmod(self.path, 0o660)
            self.identity = os.lstat(self.path)
            self.sock.listen(16)
            self.sock.settimeout(.2)
            self.thread = threading.Thread(target=self._serve, name='vsl-broker', daemon=True)
            self.thread.start()
        except Exception:
            self.close()
            raise

    def _serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(.3)
                try:
                    raw = bytearray()
                    while b'\n' not in raw and len(raw) <= MAX_REQUEST:
                        chunk = conn.recv(min(4096, MAX_REQUEST + 1 - len(raw)))
                        if not chunk:
                            break
                        raw.extend(chunk)
                    if len(raw) > MAX_REQUEST or not raw.endswith(b'\n'):
                        response = _unavailable()
                    else:
                        response = self.broker.handle(json.loads(raw.decode('utf-8')))
                    conn.sendall(_encode(response))
                except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
                    pass

    def close(self):
        self.stop.set()
        if self.sock is not None:
            self.sock.close()
        if self.thread is not None:
            self.thread.join(timeout=1)
        try:
            current = os.lstat(self.path)
            if self.identity and (current.st_dev, current.st_ino) == (self.identity.st_dev, self.identity.st_ino):
                self.path.unlink()
        except FileNotFoundError:
            pass
