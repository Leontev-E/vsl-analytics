"""Root broker contract and bounded report worker; no real credentials/network."""
import datetime
import importlib.util
import json
import os
import pathlib
import socket
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools'))
spec = importlib.util.find_spec('catalog_broker')
broker = __import__('catalog_broker') if spec else None
import catalog_sync


@unittest.skipIf(broker is None, 'broker module has not been implemented')
class BrokerV2Tests(unittest.TestCase):
    def make(self, fetch=lambda oid, start, end: {'rows': [{'clicks': 17}]}):
        obj = broker.CatalogBroker(fetch, lambda folder: self.requests.append(folder))
        obj.set_registry({'known': {'offer_id': 10801}}, last_sync=1700000000)
        self.addCleanup(obj.close)
        return obj

    def setUp(self):
        self.requests = []

    def start_server(self, server):
        if os.name == 'posix' and os.geteuid() == 0:
            # QA has no production service group; runtime ownership stays
            # strict. Only this temporary socket uses the test process GID.
            with mock.patch('grp.getgrnam', return_value=SimpleNamespace(gr_gid=os.getgid())):
                server.start()
        else:
            server.start()

    def ready(self, obj, payload):
        deadline = time.monotonic() + 2
        result = obj.handle(payload)
        while result['status'] == 'pending' and time.monotonic() < deadline:
            time.sleep(.005)
            result = obj.handle(payload)
        return result

    def test_refresh_returns_immediately_and_status_tracks_actual_publication(self):
        obj = self.make()
        result = obj.handle({'op': 'refresh', 'folder': 'new'})
        self.assertEqual(result, {'status': 'pending', 'last_sync': 1700000000})
        self.assertEqual(self.requests, ['new'])
        self.assertEqual(obj.handle({'op': 'status'})['status'], 'pending')
        obj.set_registry({'known': {'offer_id': 10801}}, last_sync=1700000001)
        self.assertEqual(obj.handle({'op': 'status'}), {'status': 'ready', 'last_sync': 1700000001})

    def test_dates_and_unknown_or_traversal_folder_fail_without_fetch(self):
        fetch = mock.Mock(return_value={'rows': []})
        obj = self.make(fetch)
        for payload in ({'op': 'traffic', 'offer': '../known', 'from': '2026-11-09', 'to': '2026-11-09'},
                        {'op': 'traffic', 'offer': 'unknown', 'from': '2026-11-09', 'to': '2026-11-09'},
                        {'op': 'traffic', 'offer': 'known', 'from': '2026-02-30', 'to': '2026-11-09'},
                        {'op': 'traffic', 'offer': 'known', 'from': '2026-11-10', 'to': '2026-11-09'}):
            self.assertEqual(obj.handle(payload)['status'], 'unavailable')
        fetch.assert_not_called()

    def test_worker_uses_server_binding_ignores_claimed_id_and_caches_30_seconds(self):
        fetch = mock.Mock(return_value={'rows': [{'clicks': 17}]})
        obj = self.make(fetch)
        payload = {'op': 'traffic', 'offer': 'known', 'offer_id': 99999,
                   'from': '2026-11-09', 'to': '2026-11-10'}
        result = self.ready(obj, payload)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['clicks'], 17)
        self.assertEqual(result['source'], 'Keitaro')
        fetch.assert_called_once_with(10801, '2026-11-09', '2026-11-10')
        self.assertEqual(obj.handle(payload), result)

    def test_expired_cache_refetches_and_revoked_folder_cannot_reuse_old_report(self):
        fetch = mock.Mock(return_value={'rows': [{'clicks': 17}]})
        obj = self.make(fetch)
        clock = [100.0]
        obj.now = lambda: clock[0]
        payload = {'op': 'traffic', 'offer': 'known', 'from': '2026-11-09', 'to': '2026-11-09'}
        self.assertEqual(self.ready(obj, payload)['clicks'], 17)
        clock[0] += 31
        self.assertEqual(self.ready(obj, payload)['clicks'], 17)
        self.assertEqual(fetch.call_count, 2)
        obj.set_registry({}, last_sync=1700000001)
        self.assertEqual(obj.handle(payload)['status'], 'unavailable')

    def test_api_exception_never_becomes_false_zero_or_exposes_message(self):
        fetch = mock.Mock(side_effect=RuntimeError('https://secret.invalid/?key=CANARY'))
        obj = self.make(fetch)
        reply = self.ready(obj, {'op': 'traffic', 'offer': 'known', 'from': '2026-11-09', 'to': '2026-11-09'})
        self.assertEqual(reply['status'], 'unavailable')
        self.assertIsNone(reply['clicks'])
        self.assertNotIn('CANARY', json.dumps(reply))

    def test_empty_is_zero_but_missing_or_invalid_clicks_is_unavailable(self):
        for reply, expected in (({'rows': []}, 0), ({}, None), ({'rows': [{}]}, None),
                                ({'rows': [{'clicks': True}]}, None),
                                ({'rows': [{'clicks': -1}]}, None),
                                ({'rows': [{'clicks': float('nan')}]}, None),
                                ({'rows': [{'clicks': 2.5}]}, None)):
            with self.subTest(reply=reply):
                obj = self.make(lambda *args: reply)
                result = self.ready(obj, {'op': 'traffic', 'offer': 'known', 'from': '2026-11-09', 'to': '2026-11-09'})
                self.assertEqual(result['clicks'], expected)
                self.assertEqual(result['status'], 'ready' if expected is not None else 'unavailable')

    def test_one_worker_queue16_and_cache256_are_bounded(self):
        release = threading.Event()
        started = threading.Event()
        def slow(*args):
            started.set()
            release.wait(2)
            return {'rows': []}
        obj = self.make(slow)
        self.addCleanup(release.set)
        day = datetime.date(2026, 1, 1)
        states = []
        for i in range(40):
            value = (day + datetime.timedelta(days=i)).isoformat()
            states.append(obj.handle({'op': 'traffic', 'offer': 'known', 'from': value, 'to': value})['status'])
            if i == 0:
                started.wait(1)
        self.assertLessEqual(obj.queue.qsize(), 16)
        self.assertLessEqual(len(obj.cache), 256)
        self.assertIn('unavailable', states)
        release.set()

    @unittest.skipUnless(hasattr(socket, 'AF_UNIX'), 'Unix socket required')
    def test_socket_roundtrip_and_oversize_request_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(pathlib.Path(directory) / 'broker.sock')
            obj = self.make()
            server = broker.UnixBrokerServer(path, obj)
            self.start_server(server)
            self.addCleanup(server.close)
            self.assertEqual(broker.broker_request(path, {'op': 'status'})['status'], 'ready')
            self.assertEqual(broker.broker_request(path, {'op': 'status', 'padding': 'x' * 9000})['status'], 'unavailable')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
                conn.settimeout(.5)
                conn.connect(path)
                conn.sendall(b'[' * 2000 + b']' * 2000 + b'\n')
                conn.recv(1024)
            self.assertEqual(broker.broker_request(path, {'op': 'status'})['status'], 'ready')

    @unittest.skipUnless(hasattr(socket, 'AF_UNIX'), 'Unix socket required')
    def test_existing_active_socket_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(pathlib.Path(directory) / 'broker.sock')
            obj = self.make()
            first = broker.UnixBrokerServer(path, obj)
            self.start_server(first)
            self.addCleanup(first.close)
            second = broker.UnixBrokerServer(path, obj)
            with self.assertRaises(RuntimeError):
                second.start()
            self.assertEqual(broker.broker_request(path, {'op': 'status'})['status'], 'ready')


class BrokerImplementationTests(unittest.TestCase):
    def test_broker_module_exists(self):
        self.assertIsNotNone(spec, 'V2 requires a root-owned local broker')

    def test_report_request_uses_exact_msk_range_id_filter_and_timeout(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"rows":[{"clicks":12}]}'
        with mock.patch.object(catalog_sync.urllib.request, 'urlopen', return_value=response) as call:
            result = catalog_sync.fetch_traffic(('https://tracker.invalid', 'synthetic-key'), 10801, '2026-11-09', '2026-11-10')
        request = call.call_args.args[0]
        data = json.loads(request.data)
        self.assertEqual(request.method, 'POST')
        self.assertEqual(call.call_args.kwargs['timeout'], 5)
        self.assertEqual(data['range'], {'from': '2026-11-09 00:00:00', 'to': '2026-11-10 23:59:59', 'timezone': 'Europe/Moscow'})
        self.assertEqual(data['dimensions'], ['offer_id', 'day'])
        self.assertEqual(data['measures'][0], 'clicks')
        self.assertIn('conversions', data['measures'])
        self.assertEqual(data['filters'], [{'name': 'offer_id', 'operator': 'IN_LIST', 'expression': [10801]}])
        self.assertEqual(data['limit'], 100)
        self.assertEqual(result['rows'][0]['clicks'], 12)


if __name__ == '__main__':
    unittest.main()
