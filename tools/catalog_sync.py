#!/usr/bin/env python3
"""Root-owned universal catalog synchronizer (Keitaro offers API -> registry).

Runs on the Keitaro host as root in the existing systemd unit. GET /offers
refreshes metadata every60s and on debounced private broker requests. Stat
scans every4s read changed indexes only and require the literal canonical
PHP include anywhere in bounded source. Registry, PHP projection, config
and no-reuse ledger retain protected atomic publication through catalog.

CLI:
  catalog_sync.py --credentials /etc/keitaro-vsl/catalog-credentials.json \
      [--root /lander] [--config /etc/keitaro-vsl/config.json] \
      [--projection /etc/keitaro-vsl/client.json] \
      [--registry /etc/keitaro-vsl/registry.json] \
      [--ledger /var/lib/keitaro-vsl/catalog-ledger.json] \
      [--interval 60] [--socket /etc/keitaro-vsl/catalog.sock] \
      [--once] [--offers-file fixtures/offers.json]

--offers-file replaces the API GET for offline testing. Transient API
failures keep the last valid files untouched. No secret is ever logged.
"""
import argparse
import json
import os
import pathlib
import queue
import signal
import stat
import sys
import threading
import time
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'backend'))
import catalog  # noqa: E402
from catalog_broker import CatalogBroker, UnixBrokerServer  # noqa: E402
from trackers import KeitaroAdapter, get_adapter  # noqa: E402

API_TIMEOUT = 30
MAX_PAYLOAD_BYTES = 64 * 1024 * 1024   # bounded read; larger = truncated
MAX_OFFERS = 200000
SCAN_SECONDS = 30
_DEFAULT_ADAPTER = KeitaroAdapter()


def log(msg):
    sys.stderr.write('catalog-sync: %s\n' % msg)
    sys.stderr.flush()


def log_error(exc):
    """Privacy hardening: never log URLs, paths or key material from
    exceptions - only the exception type name."""
    log('failed (%s)' % type(exc).__name__)


def load_credentials(path):
    """Root credential JSON path only: {"url": ..., "key": ...}
    (actual protected file keys). Never logged, never printed."""
    d = catalog.load_json(path)
    if not isinstance(d, dict):
        raise ValueError('credentials file is not an object')
    url = d.get('url')
    key = d.get('key')
    if not url or not key:
        raise ValueError('credentials file misses url/key')
    return url, key


def fetch_offers(creds, timeout=API_TIMEOUT):
    return _DEFAULT_ADAPTER.fetch_offers(creds, timeout=timeout)


def fetch_traffic(creds, offer_id, start, end):
    return _DEFAULT_ADAPTER.fetch_traffic(creds, offer_id, start, end)


def fetch_catalog_traffic(creds, offer_ids, start, end):
    return _DEFAULT_ADAPTER.fetch_catalog_traffic(creds, offer_ids, start, end)


def fetch_conversions(creds, offer_id, start, end, limit):
    return _DEFAULT_ADAPTER.fetch_conversions(creds, offer_id, start, end, limit)


def inspectable_folders(offers, roots, existing):
    """Metadata candidates only; bounded source opt-in is checked afterwards.

    The complete metadata snapshot still resolves duplicates. This filter
    never reads source, so include location and arbitrary player code do not
    affect discovery. FolderInventory supplies stat-based incremental reads.
    """
    folders = set()
    inventory = catalog.FolderInventory()
    for o in offers:
        if not isinstance(o, dict) or o.get('state') != 'active':
            continue
        if o.get('offer_type') != 'local':
            continue
        ao = o.get('action_options')
        folder = ao.get('folder') if isinstance(ao, dict) else None
        if (not isinstance(folder, str) or not catalog.FOLDER_RE.fullmatch(folder)
                or folder in ('.', '..')):
            continue
        # This is only a metadata candidate filter. Include matching happens
        # in bounded PHP code anywhere in index.php, with cached stat scans.
        if catalog._identity_matches(o, folder):
            if folder in existing or inventory.inspect(roots, folder)[0] is not None:
                folders.add(folder)
    return folders


class CatalogDaemon:
    """Root-owned metadata fetch, <=4s stat discovery and private broker.

    A slow Admin API fetch runs independently of scans using the most recent
    successful metadata. There is at most one metadata request and one click
    report worker; repeated explicit refreshes share the two-second debounce.
    """
    def __init__(self, args, metadata_fetch=None, now=time.time):
        self.args = args
        self.now = now
        self.roots = catalog._normalize_roots(args.root)
        self.inventory = catalog.FolderInventory()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.metadata_fetch = metadata_fetch or self._fetch_metadata
        self.metadata_busy = False
        self.metadata_thread = None
        self.metadata_results = queue.Queue(maxsize=1)
        self.offers = None
        self.last_metadata_attempt = None
        self.last_metadata_success = None
        self.last_forced_attempt = None
        self.force_requested = False
        self.forced_busy = False
        self.metadata_failed = False
        self.requested_folders = set()
        self.next_scan = 0
        tracker_name = getattr(args, 'tracker', 'keitaro')
        if not isinstance(tracker_name, str):
            tracker_name = 'keitaro'
        tz_name = getattr(args, 'timezone', 'Europe/Moscow')
        if not isinstance(tz_name, str):
            tz_name = 'Europe/Moscow'
        self.tracker_name = tracker_name
        self.adapter = get_adapter(tracker_name, timezone=tz_name)
        self.broker = CatalogBroker(self._fetch_traffic, self.request_refresh, now=now,
                                    catalog_fetch=self._fetch_catalog_traffic,
                                    conversions_fetch=self._fetch_conversions,
                                    source=self.adapter.name if self.adapter else 'Tracker')

    def _fetch_metadata(self):
        if self.args.offers_file:
            offers = catalog.load_json(self.args.offers_file)
            if not isinstance(offers, list) or not offers or len(offers) > MAX_OFFERS:
                raise ValueError('invalid offline offers')
            return offers
        if self.adapter and self.tracker_name != 'keitaro':
            return self.adapter.fetch_offers(load_credentials(self.args.credentials))
        return fetch_offers(load_credentials(self.args.credentials))

    def _fetch_traffic(self, offer_id, start, end):
        if not self.args.credentials:
            raise ValueError('no root credentials')
        creds = load_credentials(self.args.credentials)
        if self.adapter and self.tracker_name != 'keitaro':
            return self.adapter.fetch_traffic(creds, offer_id, start, end)
        return fetch_traffic(creds, offer_id, start, end)

    def _fetch_catalog_traffic(self, offer_ids, start, end):
        if not self.args.credentials:
            raise ValueError('no root credentials')
        creds = load_credentials(self.args.credentials)
        if self.adapter and self.tracker_name != 'keitaro':
            return self.adapter.fetch_catalog_traffic(creds, offer_ids, start, end)
        return fetch_catalog_traffic(creds, offer_ids, start, end)

    def _fetch_conversions(self, offer_id, start, end, limit):
        if not self.args.credentials:
            raise ValueError('no root credentials')
        creds = load_credentials(self.args.credentials)
        if self.adapter and self.tracker_name != 'keitaro':
            return self.adapter.fetch_conversions(creds, offer_id, start, end, limit)
        return fetch_conversions(creds, offer_id, start, end, limit)

    def request_refresh(self, folder=None):
        with self.lock:
            self.force_requested = True
            # Never let untrusted signed folder names grow root memory.
            if folder is not None and len(self.requested_folders) < 256:
                self.requested_folders.add(folder)
        self.wake.set()

    def _start_metadata(self, now, forced):
        self.metadata_busy = True
        self.last_metadata_attempt = now
        self.forced_busy = forced
        if forced:
            self.last_forced_attempt = now
            self.force_requested = False
        def fetch():
            try:
                result = (True, self.metadata_fetch())
            except Exception as exc:
                result = (False, type(exc).__name__)
            self.metadata_results.put(result)
            self.metadata_busy = False
            self.wake.set()
        self.metadata_thread = threading.Thread(target=fetch, name='vsl-metadata', daemon=True)
        self.metadata_thread.start()

    def cycle(self):
        now = self.now()
        updated = False
        try:
            success, value = self.metadata_results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.forced_busy = False
            if success:
                self.offers = value
                self.last_metadata_success = now
                self.metadata_failed = False
                updated = True
            else:
                self.metadata_failed = True
                self.broker.sync_failed()
                log('failed (%s)' % value)   # exception type only
        with self.lock:
            forced = self.force_requested and (self.last_forced_attempt is None or now - self.last_forced_attempt >= 2)
            # The full offer list is ~8 MB of Keitaro JSON. New folders force a
            # targeted refresh on their first visit, so the periodic pull is slow.
            periodic = self.last_metadata_attempt is None or now - self.last_metadata_attempt >= max(1, self.args.interval)
            if not self.metadata_busy and self.metadata_results.empty() and (forced or periodic):
                self._start_metadata(now, forced)
            requested = set(self.requested_folders)
            if self.offers is not None and (updated or requested or now >= self.next_scan):
                self.requested_folders.clear()
                scan = True
                # A full stat pass over ~10k Keitaro offers is CPU-bound under the
                # unit's 20% quota. New includes still register at once: their
                # first beacon requests a targeted folder refresh.
                self.next_scan = now + SCAN_SECONDS
            else:
                scan = False
        if scan:
            for folder in requested:
                self.inventory.entries.pop(folder, None)
            catalog.refresh(self.offers, self.roots, self.args.config, self.args.projection,
                            registry_path=self.args.registry, ledger_path=self.args.ledger,
                            inventory=self.inventory, skip_unchanged=True)
            config = catalog.load_json(self.args.config)
            self.broker.set_registry(config.get('registry', {}), self.last_metadata_success)
        with self.lock:
            pending = self.force_requested or self.forced_busy
        if pending:
            with self.broker.lock:
                self.broker.sync_status = 'pending'
        elif self.metadata_failed:
            self.broker.sync_failed()

    def seed_registry(self):
        """Serve Keitaro reports for the last published registry right after a
        restart; the first full scan of every lander can take minutes."""
        try:
            config = catalog.load_json(self.args.config)
            registry = config.get('registry') if isinstance(config, dict) else None
            if isinstance(registry, dict) and registry:
                self.broker.set_registry(registry, None)
                with self.broker.lock:
                    self.broker.sync_status = 'pending'
        except (OSError, ValueError):
            pass

    def run(self):
        self.seed_registry()
        while not self.stop.is_set():
            self.wake.clear()
            try:
                self.cycle()
            except Exception as exc:
                self.broker.sync_failed()
                log_error(exc)
            self.wake.wait(.25)

    def close(self):
        self.stop.set()
        self.wake.set()
        self.broker.close()
        if self.metadata_thread is not None:
            self.metadata_thread.join(timeout=.2)


def run_once(args):
    roots = catalog._normalize_roots(args.root)
    cfg = catalog.load_json(args.config)
    existing = cfg.get('registry') if isinstance(cfg, dict) and isinstance(cfg.get('registry'), dict) else {}

    if args.offers_file:
        offers = catalog.load_json(args.offers_file)
    else:
        if not args.credentials:
            raise SystemExit('--credentials is required without --offers-file')
        adapter = get_adapter(getattr(args, 'tracker', 'keitaro'), timezone=getattr(args, 'timezone', 'Europe/Moscow'))
        offers = adapter.fetch_offers(load_credentials(args.credentials)) if (adapter and getattr(args, 'tracker', 'keitaro') != 'keitaro') else fetch_offers(load_credentials(args.credentials))

    # The complete snapshot resolves identities; source opt-in is bounded
    # PHP syntax anywhere in the index, never just a prefix marker.
    folders = inspectable_folders(offers, roots, existing)
    summary = catalog.refresh(
        offers, roots, args.config, args.projection,
        registry_path=args.registry, ledger_path=args.ledger,
        inspectable=folders)
    log('ok: registered=%(registered)d unattributed=%(unattributed)d '
        'excluded=%(excluded)d' % summary)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description='Source opt-in catalog synchronizer')
    ap.add_argument('--credentials', default=None,
                    help='JSON path with Keitaro API root credentials (never logged)')
    ap.add_argument('--root', default='/lander',
                    help='lander root scanned for offer folders')
    ap.add_argument('--config', default='/etc/keitaro-vsl/config.json')
    ap.add_argument('--projection', default='/etc/keitaro-vsl/client.json')
    ap.add_argument('--registry', default='/etc/keitaro-vsl/registry.json')
    ap.add_argument('--ledger', default='/etc/keitaro-vsl/catalog-ledger.json',
                    help='identity ledger (unit ReadWritePaths=/etc/keitaro-vsl only)')
    ap.add_argument('--interval', type=int, default=60,
                    help='sync period in seconds (API cache window)')
    ap.add_argument('--socket', default='/etc/keitaro-vsl/catalog.sock',
                    help='private root:keitaro-vsl Unix broker socket')
    ap.add_argument('--once', action='store_true', help='single sync then exit')
    ap.add_argument('--offers-file', default=None,
                    help='offline fixture replacing the API GET (testing only)')
    ap.add_argument('--tracker', default='keitaro',
                    help='tracker adapter name or module:Class (default: keitaro)')
    ap.add_argument('--timezone', default='Europe/Moscow',
                    help='IANA timezone for tracker reports (default: Europe/Moscow)')
    args = ap.parse_args(argv)

    if args.once:
        try:
            run_once(args)
        except Exception as e:
            # same redaction as the daemon loop: never URLs, paths or key
            # material from the exception message/traceback
            log_error(e)
            return 1
        return 0
    if not args.credentials and not args.offers_file:
        ap.error('--credentials is required without --offers-file')
    daemon = CatalogDaemon(args)
    server = UnixBrokerServer(args.socket, daemon.broker)
    previous_term = signal.getsignal(signal.SIGTERM)
    def stop_daemon(signum, frame):
        daemon.stop.set()
        daemon.wake.set()
    signal.signal(signal.SIGTERM, stop_daemon)
    try:
        server.start()
        daemon.run()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        daemon.close()
        signal.signal(signal.SIGTERM, previous_term)
    return 0


if __name__ == '__main__':
    sys.exit(main())
