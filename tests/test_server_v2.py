import datetime
import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'backend'))
import server


class ServerV2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = {'token_secret': 'aa' * 32, 'cookie_secret': 'bb' * 32,
                    'db_path': self.tmp.name + '/events.db',
                    'registry': {'one': {'name': '10740 One', 'offer_name': 'One', 'offer_id': 10740}}}
        self.app = server.App(self.cfg)

    def tearDown(self):
        self.app.close()
        self.tmp.cleanup()

    def send(self, folder='one', seq=1):
        token = self.app.sign_token({'offer': folder, 'sid': 'c' * 32,
                                    'exp': int(time.time()) + 7200, 'test': False})
        return self.app.ingest({'token': token, 'events': [{'seq': seq, 'type': 'page'}]})

    def test_new_ingest_is_compact_and_summary_compatible(self):
        self.send()
        with self.app.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0], 0)
        self.assertEqual(self.app.summary()['totals']['sessions'], 1)

    def test_unknown_signed_first_beacon_is_durable_until_catalog_publish(self):
        p = pathlib.Path(self.tmp.name) / 'registry.json'
        p.write_text(json.dumps(self.cfg['registry']))
        self.app.cfg['registry_path'] = str(p)
        with patch('server.broker_request', return_value={'status': 'pending'}):
            result = self.send('new')
        self.assertEqual(result['accepted'], 1)
        self.assertEqual(result['registration'], 'pending')
        self.assertIsNone(result['offer_id'])
        self.assertNotIn('new', [o['key'] for o in self.app.offers({})['items']])
        p.write_text(json.dumps(dict(self.cfg['registry'], new={'name': '10742 New', 'offer_id': 10742})))
        self.app.refresh_registry()
        data = self.app.stats({'offer': ['new']})
        self.assertEqual(data['offer']['offer_id'], 10742)
        self.assertEqual(data['metrics']['opens'], 1)

    def test_retired_identity_never_becomes_pending(self):
        self.app.registry.clear()
        self.app.cfg['registry_path'] = self.tmp.name + '/missing'
        with self.assertRaises(server.Reject):
            self.send()

    def test_registry_thousands_search_and_pagination(self):
        p = pathlib.Path(self.tmp.name) / 'registry.json'
        rows = {f'offer{i}': {'name': f'{i+1} Landing', 'offer_id': i+1} for i in range(1500)}
        p.write_text(json.dumps(rows))
        self.app.cfg['registry_path'] = str(p)
        self.app.refresh_registry()
        self.assertEqual(len(self.app.registry), 1500)
        with patch('server.broker_request', return_value={'status': 'ready', 'last_sync': int(time.time())}):
            page = self.app.offers({'offset': ['12'], 'limit': ['12']})
            self.assertEqual((page['total'], len(page['items']), page['offset']), (1500, 12, 12))
            found = self.app.offers({'q': ['1500']})
            self.assertEqual(found['total'], 1)
            self.assertEqual(found['items'][0]['offer_id'], 1500)

    def test_msk_midnight_and_calendar_validation(self):
        start, end, dates = self.app.date_range({'from': ['2026-11-09'], 'to': ['2026-11-09']}, now=1794230000)
        self.assertEqual(datetime.datetime.fromtimestamp(start, datetime.timezone.utc).isoformat(), '2026-11-08T21:00:00+00:00')
        self.assertEqual(end-start, 86400)
        self.assertEqual(dates['timezone'], 'Europe/Moscow')
        for q in ({'from': ['bad']}, {'from': ['2026-11-09'], 'to': ['2026-11-08']}, {'from': ['2026-11-09', '2026-11-08']}):
            with self.assertRaises(server.Reject): self.app.date_range(q, now=1794230000)

    def test_unknown_stats_and_invalid_paging_are_rejected(self):
        with self.assertRaises(server.Reject): self.app.stats({'offer': ['missing']})
        for q in ({'limit': ['51']}, {'offset': ['-1']}, {'limit': ['1', '2']}):
            with self.assertRaises(server.Reject): self.app.offers(q)

    def test_lifecycle_events_and_long_session_sequence(self):
        for event in ({'seq': 4096, 'type': 'leave', 't': 100}, {'seq': 2020, 'type': 'heartbeat'}):
            self.assertEqual(self.app.validate_event(event), event)
        with self.assertRaises(server.Reject): self.app.validate_event({'seq': 4097, 'type': 'page'})

    def test_tracker_failure_is_unavailable_never_false_zero(self):
        with patch('server.broker_request', return_value={'status': 'unavailable', 'clicks': None}):
            data = self.app.keitaro({'offer': ['one']})
        self.assertIsNone(data['clicks'])
        self.assertEqual(data['status'], 'unavailable')

    def test_exact_numeric_id_wins_over_source_ids_in_clone_names(self):
        self.app.registry['clone']={'name':'10742 Copy of10740','offer_name':'Copy of10740','offer_id':10742}
        with patch('server.broker_request',return_value={'status':'ready','last_sync':int(time.time())}):
            found=self.app.offers({'q':['10740']})
            self.assertEqual([x['offer_id'] for x in found['items']],[10740])
            self.assertEqual(self.app.offers({'q':['Copy']})['total'],1)
            self.assertEqual(self.app.offers({'q':['1074']})['total'],2)


if __name__ == '__main__': unittest.main()
