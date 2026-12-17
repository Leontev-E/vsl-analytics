"""V3: Keitaro click linkage, lead attribution, completion, catalog metrics."""
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools'))
import analytics_store
import catalog_broker
import catalog_sync
import server
from analytics_store import AnalyticsStore


def stamp(day, hour=0):
    return datetime.datetime.fromisoformat(day).replace(
        hour=hour, tzinfo=datetime.timezone(datetime.timedelta(hours=3))).timestamp()


def watch(ranges, duration=1000, kt=None, ended=False):
    ev = [{'type': 'page', **({'kt': kt} if kt else {})}, {'type': 'play', 't': 0},
          {'type': 'duration', 't': duration}]
    for a, b in ranges:
        t = a
        while t < b:
            step = min(10, b - t)
            ev.append({'type': 'time', 't': t + step, 'delta': step})
            t += step
    if ended:
        ev.append({'type': 'ended'})
    return [dict(seq=i + 1, **e) for i, e in enumerate(ev)]


class StoreV3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = stamp('2026-11-10', 12)
        self.store = AnalyticsStore(pathlib.Path(self.tmp.name) / 'a.db', now=lambda: self.now)
        self.addCleanup(self.store.close)

    def add(self, sid, events, started=None):
        self.store.ingest('a', sid, False, events, (started or self.now) + 7200)

    def metrics(self):
        return self.store.stats('a', stamp('2026-11-10'), stamp('2026-11-11'), now=self.now)['metrics']

    def test_completion_counts_viewers_who_reached_the_end_through_a_content_gap(self):
        # 0-883 s and 948-1000 s watched: the 60 s jump is not counted as watch.
        self.add('gap', watch([(0, 883), (948, 1000)], ended=True))
        self.add('seek-end', watch([(0, 300), (960, 1000)], ended=True))  # 34%: no
        self.add('quit', watch([(0, 900)]))  # never reached the final 5%
        m = self.metrics()
        self.assertEqual(m['plays'], 3)
        self.assertEqual(m['completions'], 1)

    def test_strict_full_coverage_still_completes_without_ended(self):
        self.add('full', watch([(0, 960)]))
        self.assertEqual(self.metrics()['completions'], 1)

    def test_kt_first_valid_value_is_kept_and_attribution_covers_active_and_archived(self):
        self.add('one', watch([(0, 500)], kt='2uc8b0921n5op'))
        self.add('two', [{'seq': 1, 'type': 'page', 'kt': 'BAD!'}])
        self.add('three', [{'seq': 1, 'type': 'page'}])
        rows = self.store.attribution('a', stamp('2026-11-10'), stamp('2026-11-11'))
        self.assertEqual(rows, [('2uc8b0921n5op', 1, 50, 0, 0)])
        self.now += 7201  # expire and archive
        self.store.cleanup(now=self.now)
        rows = self.store.attribution('a', stamp('2026-11-10'), stamp('2026-11-11'))
        self.assertEqual(rows, [('2uc8b0921n5op', 1, 50, 0, 0)])
        self.assertEqual(self.metrics()['opens'], 3)

    def test_linked_session_rows_follow_daily_retention(self):
        self.add('old', [{'seq': 1, 'type': 'page', 'kt': 'abcdef123'}])
        self.now += 7201
        self.store.cleanup(now=self.now)
        self.now += 31 * 86400
        self.store.cleanup(now=self.now)
        with self.store._c as c:
            self.assertEqual(c.execute('SELECT count(*) FROM vsl_session').fetchone()[0], 0)

    def test_video_length_is_the_dominant_played_file(self):
        for i in range(9):
            self.add('same%d' % i, watch([(0, 100)], duration=988.3))
        self.add('rounding', watch([(0, 100)], duration=988.4))
        m = self.metrics()
        self.assertEqual((m['video_duration'], m['video_duration_share']), (988.3, 100.0))
        for i in range(4):
            self.add('other%d' % i, watch([(0, 100)], duration=600))
        m = self.metrics()
        self.assertEqual((m['video_duration'], m['video_duration_share']), (988.3, 71.4))

    def test_video_length_is_absent_without_known_duration(self):
        self.add('page', [{'seq': 1, 'type': 'page'}])
        m = self.metrics()
        self.assertEqual((m['video_duration'], m['video_duration_share']), (None, None))

    def test_wal_uses_normal_synchronous(self):
        self.assertEqual(self.store._c.execute('PRAGMA synchronous').fetchone()[0], 1)


class ServerV3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = server.App({'token_secret': 'aa' * 32, 'cookie_secret': 'bb' * 32,
                               'db_path': self.tmp.name + '/e.db',
                               'registry': {'one': {'name': 'One', 'offer_name': 'One', 'offer_id': 10740},
                                            'two': {'name': 'Two', 'offer_name': 'Two', 'offer_id': 10741},
                                            'idle': {'name': 'Idle', 'offer_name': 'Idle', 'offer_id': 10700}}})
        self.addCleanup(self.app.close)

    def send(self, events, folder='one', sid=None):
        token = self.app.sign_token({'offer': folder, 'sid': sid or os.urandom(16).hex(),
                                     'exp': int(time.time()) + 7200, 'test': False})
        return self.app.ingest({'token': token, 'events': events})

    def test_kt_only_on_page_and_only_sub_id_shaped(self):
        self.app.validate_event({'seq': 1, 'type': 'page', 'kt': '2uc8b0921n5op'})
        for bad in ({'seq': 1, 'type': 'page', 'kt': '{subid}'}, {'seq': 1, 'type': 'page', 'kt': 'bad!click'},
                    {'seq': 2, 'type': 'play', 'kt': 'abcdef12'}, {'seq': 1, 'type': 'page', 'kt': 12345678}):
            with self.assertRaises(server.Reject):
                self.app.validate_event(bad)

    def test_early_beacon_and_client_page_are_one_open(self):
        sid = os.urandom(16).hex()
        self.send([{'seq': 1, 'type': 'page', 'kt': 'abcdef123'}], sid=sid)
        r = self.send([{'seq': 1, 'type': 'page', 'kt': 'abcdef123'}, {'seq': 2, 'type': 'heartbeat'}], sid=sid)
        self.assertEqual(r['duplicates'], 1)
        today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).date().isoformat()
        self.assertEqual(self.app.stats({'offer': ['one'], 'from': [today], 'to': [today]})['metrics']['opens'], 1)

    def test_leads_join_by_sub_id_and_depth_bucket(self):
        events = lambda kt, secs: [dict(seq=i + 1, **e) for i, e in enumerate(
            [{'type': 'page', 'kt': kt}, {'type': 'play', 't': 0}, {'type': 'duration', 't': 100}] +
            [{'type': 'time', 't': t, 'delta': 10} for t in range(10, secs + 1, 10)] + [{'type': 'ended'}] * (secs >= 100))]
        self.send(events('aaaaaa1', 100))   # complete, sale
        self.send(events('aaaaaa2', 30))    # 25-50, lead
        self.send(events('aaaaaa3', 30))    # 25-50, nothing
        self.send([{'seq': 1, 'type': 'page', 'kt': 'aaaaaa4'}])  # not played, rejected
        self.send([{'seq': 1, 'type': 'page'}])  # unlinked
        conv = {'status': 'ready', 'items': [['aaaaaa1', 's'], ['aaaaaa1', 'l'], ['aaaaaa2', 'l'],
                                             ['aaaaaa4', 'r'], ['zzzzzz9', 's']], 'truncated': False}
        with mock.patch('server.broker_request', return_value=conv):
            r = self.app.leads({'offer': ['one']})
        self.assertEqual((r['linked_sessions'], r['conversions_total'], r['conversions_linked']), (4, 4, 3))
        b = {x['key']: x for x in r['buckets']}
        self.assertEqual((b['none']['sessions'], b['none']['conversions'], b['none']['rejected']), (1, 1, 1))
        self.assertEqual((b['25-50']['sessions'], b['25-50']['conversions'], b['25-50']['cr']), (2, 1, 50.0))
        self.assertEqual((b['90-100']['sessions'], b['90-100']['sales']), (1, 1))
        self.assertEqual(r['groups']['completed'], {'sessions': 1, 'conversions': 1, 'sales': 1, 'cr': 100.0})
        self.assertEqual(r['groups']['not_completed']['sessions'], 2)

    def test_leads_pending_is_not_a_false_zero(self):
        with mock.patch('server.broker_request', return_value={'status': 'pending'}):
            self.assertEqual(self.app.leads({'offer': ['one']})['status'], 'pending')

    def test_catalog_adds_keitaro_metrics_filters_and_sorts(self):
        self.send([{'seq': 1, 'type': 'page'}], folder='one')
        kt = {'status': 'ready', 'offers': {'one': {'clicks': 5, 'conversions': 1, 'sales': 0, 'rejected': 0},
                                            'two': {'clicks': 90, 'conversions': 4, 'sales': 2, 'rejected': 0}}}
        def fake(path, payload, timeout=0):
            return kt if payload.get('op') == 'catalog_traffic' else {'status': 'ready', 'last_sync': time.time()}
        with mock.patch('server.broker_request', side_effect=fake):
            r = self.app.offers({'traffic': ['1'], 'sort': ['clicks']})
            self.assertEqual([i['key'] for i in r['items']], ['two', 'one'])
            self.assertEqual(r['items'][0]['keitaro']['conversions'], 4)
            self.assertEqual(r['total'], 2)
            self.assertEqual(len(self.app.offers({})['items']), 3)
            with self.assertRaises(server.Reject):
                self.app.offers({'sort': ['drop table']})

    def test_registry_file_is_parsed_only_after_a_change(self):
        p = pathlib.Path(self.tmp.name) / 'registry.json'
        p.write_text(json.dumps({'one': {'name': 'One', 'offer_id': 10740}}))
        self.app.cfg['registry_path'] = str(p)
        self.app.refresh_registry()
        with mock.patch('json.load', side_effect=AssertionError('reparsed')):
            self.app.refresh_registry()

    def test_versioned_assets_are_cacheable(self):
        import http.client, threading
        srv = server.make_server(self.app, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        def head(path):
            c = http.client.HTTPConnection('127.0.0.1', port, timeout=5); c.request('GET', path)
            r = c.getresponse(); r.read(); c.close(); return r.status, r.getheader('Cache-Control')
        self.assertEqual(head('/_vsl/client.js?v=0123456789ab'), (200, 'public, max-age=604800, immutable'))
        self.assertEqual(head('/_vsl/client.js'), (200, 'no-cache'))
        self.assertEqual(head('/_vsl/api/leads'), (401, 'no-store'))


class BrokerV3(unittest.TestCase):
    def make(self, fetch=None, catalog=None, conversions=None):
        obj = catalog_broker.CatalogBroker(fetch or (lambda *a: {'rows': []}), lambda f: None,
                                           catalog_fetch=catalog, conversions_fetch=conversions)
        obj.set_registry({'one': {'offer_id': 10740}, 'two': {'offer_id': 10741}}, last_sync=1)
        self.addCleanup(obj.close)
        return obj

    def ready(self, obj, payload):
        deadline = time.monotonic() + 2
        result = obj.handle(payload)
        while result['status'] == 'pending' and time.monotonic() < deadline:
            time.sleep(.005)
            result = obj.handle(payload)
        return result

    def test_daily_report_sums_measures_and_keeps_days(self):
        rows = [{'offer_id': 10740, 'day': '2026-11-09', 'clicks': 10, 'campaign_unique_clicks': 6, 'conversions': 2,
                 'leads': 1, 'sales': 1, 'rejected': 0, 'revenue': 30.5, 'cost': 10.25, 'profit': 20.25},
                {'offer_id': 10740, 'day': '2026-11-10', 'clicks': 5, 'campaign_unique_clicks': 3, 'conversions': 1,
                 'leads': 1, 'sales': 0, 'rejected': 0, 'revenue': 0, 'cost': 4, 'profit': -4}]
        r = self.ready(self.make(lambda *a: {'rows': rows}),
                       {'op': 'traffic', 'offer': 'one', 'from': '2026-11-09', 'to': '2026-11-10'})
        self.assertEqual((r['clicks'], r['unique_clicks'], r['conversions'], r['sales']), (15, 9, 3, 1))
        self.assertEqual((r['revenue'], r['cost'], r['profit']), (30.5, 14.25, 16.25))
        self.assertEqual([d['date'] for d in r['daily']], ['2026-11-09', '2026-11-10'])

    def test_duplicate_or_foreign_rows_are_unavailable(self):
        for rows in ([{'day': '2026-11-09', 'clicks': 1}, {'day': '2026-11-09', 'clicks': 1}],
                     [{'offer_id': 1, 'clicks': 1}], [{'clicks': 1}, {'clicks': 2}]):
            r = self.ready(self.make(lambda *a, rows=rows: {'rows': rows}),
                           {'op': 'traffic', 'offer': 'one', 'from': '2026-11-09', 'to': '2026-11-10'})
            self.assertEqual(r['status'], 'unavailable')

    def test_catalog_traffic_maps_ids_to_folders_in_one_request(self):
        calls = []
        def catalog(ids, start, end):
            calls.append(ids)
            return {'rows': [{'offer_id': 10741, 'clicks': 7, 'conversions': 1, 'sales': 1, 'rejected': 0}]}
        obj = self.make(catalog=catalog)
        r = self.ready(obj, {'op': 'catalog_traffic', 'from': '2026-11-10', 'to': '2026-11-10'})
        self.assertEqual(r['offers'], {'two': {'clicks': 7, 'conversions': 1, 'sales': 1, 'rejected': 0}})
        self.assertEqual(calls, [[10740, 10741]])
        self.assertEqual(obj.handle({'op': 'catalog_traffic', 'from': '2026-11-10', 'to': '2026-11-10'}), r)

    def test_conversions_are_compact_and_report_truncation(self):
        rows = [{'sub_id': 'abc123def', 'status': 'sale'}, {'sub_id': 'BAD ID', 'status': 'lead'},
                {'sub_id': 'xyz987abc', 'status': 'trash'}]
        obj = self.make(conversions=lambda oid, a, b, limit: {'rows': rows, 'total': 9})
        r = self.ready(obj, {'op': 'conversions', 'offer': 'one', 'from': '2026-11-01', 'to': '2026-11-10'})
        self.assertEqual(r['items'], [['abc123def', 's'], ['xyz987abc', 'o']])
        self.assertTrue(r['truncated'])

    def test_startup_before_first_registry_is_pending_not_outage(self):
        obj = catalog_broker.CatalogBroker(lambda *a: {'rows': []}, lambda f: None, catalog_fetch=lambda *a: {'rows': []})
        self.addCleanup(obj.close)
        self.assertEqual(obj.handle({'op': 'traffic', 'offer': 'one', 'from': '2026-11-10', 'to': '2026-11-10'})['status'], 'pending')
        self.assertEqual(obj.handle({'op': 'catalog_traffic', 'from': '2026-11-10', 'to': '2026-11-10'})['status'], 'pending')

    def test_daemon_seeds_last_published_registry_before_first_scan(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / 'config.json'
            cfg.write_text(json.dumps({'registry': {'one': {'offer_id': 10740, 'name': 'x'}}}))
            args = mock.Mock(config=str(cfg), root=td, interval=300, credentials=None, offers_file=None)
            daemon = catalog_sync.CatalogDaemon(args)
            self.addCleanup(daemon.broker.close)
            daemon.seed_registry()
            self.assertEqual(daemon.broker.registry['one']['offer_id'], 10740)
            self.assertEqual(daemon.broker.handle({'op': 'status'})['status'], 'pending')
            self.assertNotEqual(daemon.broker.handle({'op': 'traffic', 'offer': 'one', 'from': '2026-11-10', 'to': '2026-11-10'})['status'], 'unavailable')

    def test_missing_fetchers_fail_closed(self):
        obj = self.make()
        self.assertEqual(obj.handle({'op': 'catalog_traffic', 'from': '2026-11-10', 'to': '2026-11-10'})['status'], 'unavailable')
        self.assertEqual(obj.handle({'op': 'conversions', 'offer': 'one', 'from': '2026-11-10', 'to': '2026-11-10'})['status'], 'unavailable')

    def test_report_requests_use_msk_range_and_exact_filters(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b'{"rows":[]}'
        with mock.patch.object(catalog_sync.urllib.request, 'urlopen', return_value=response) as call:
            catalog_sync.fetch_conversions(('https://t.invalid', 'k'), 10740, '2026-11-01', '2026-11-10', 20000)
            catalog_sync.fetch_catalog_traffic(('https://t.invalid', 'k'), [1, 2], '2026-11-10', '2026-11-10')
        conv, cat = [json.loads(c.args[0].data) for c in call.call_args_list]
        self.assertTrue(call.call_args_list[0].args[0].full_url.endswith('/admin_api/v1/conversions/log'))
        self.assertEqual(conv['columns'], ['sub_id', 'status'])
        self.assertEqual(conv['filters'], [{'name': 'offer_id', 'operator': 'EQUALS', 'expression': 10740}])
        self.assertEqual(cat['range']['timezone'], 'Europe/Moscow')
        self.assertEqual(cat['filters'][0]['expression'], [1, 2])


@unittest.skipUnless(subprocess.run(['php', '-v'], capture_output=True).returncode == 0 if os.name else False, 'php required')
class IncludeV3(unittest.TestCase):
    def render(self, head):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td); (d / 'offer').mkdir(); cfg = d / 'client.json'
            cfg.write_text(json.dumps({'token_secret': 'aa' * 32, 'registry': {'offer': {'selector': 'auto-bunny', 'discovery': True}}}))
            index = d / 'offer/index.php'
            index.write_text('<?php @include ' + repr(str(ROOT / 'include.php')) + '; ?><html>' + head + '<body>KEEP</body></html>')
            return subprocess.run(['php', str(index)], env=dict(os.environ, VSL_CONFIG=str(cfg)),
                                  capture_output=True, text=True, check=True).stdout

    def test_early_open_beacon_follows_meta_charset_and_uses_page_seq1(self):
        out = self.render('<head><meta charset="utf-8"><link rel="stylesheet" href="a.css"></head>')
        self.assertLess(out.index('<meta charset="utf-8">'), out.index('sendBeacon'))
        self.assertLess(out.index('sendBeacon'), out.index('a.css'))
        self.assertIn('e={seq:1,type:"page"}', out)
        self.assertIn('var k="{subid}"', out)
        self.assertIn('&quot;kt&quot;:&quot;{subid}&quot;', out)
        token = re.search(r'token:"([^"]+)"', out)[1]
        self.assertIn(token, out.split('data-vsl=')[1])

    def test_without_meta_the_beacon_opens_the_head(self):
        out = self.render('<head lang="es"><script>x=1</script></head>')
        self.assertTrue(out.startswith('<html><head lang="es"><script>(function(){'))

    def test_no_head_is_untouched(self):
        self.assertEqual(self.render(''), '<html><body>KEEP</body></html>')


if __name__ == '__main__':
    unittest.main()


class PreviewV38(unittest.TestCase):
    """Muted autoplay before the first sound is a teaser, not watching."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = stamp('2026-11-10', 12)
        self.store = AnalyticsStore(pathlib.Path(self.tmp.name) / 'a.db', now=lambda: self.now)
        self.addCleanup(self.store.close)

    def add(self, sid, events):
        self.store.ingest('a', sid, False, [dict(seq=i + 1, **e) for i, e in enumerate(events)], self.now + 7200)

    def state(self, sid):
        return json.loads(self.store._c.execute('SELECT state FROM vsl_active WHERE sid=?', (sid,)).fetchone()[0])

    def teaser(self, until):
        return [{'type': 'page'}, {'type': 'duration', 't': 848}, {'type': 'play', 'conscious': False, 'preview': True}] + [
            {'type': 'time', 't': t, 'delta': 5, 'muted': True, 'visible': True, 'conscious': False, 'preview': True}
            for t in range(5, until + 1, 5)]

    def test_muted_autoplay_is_not_a_view_until_the_sound_is_on(self):
        self.add('never-tapped', self.teaser(60))
        self.add('tapped', self.teaser(15) + [{'type': 'play', 'conscious': True}, {'type': 'seek', 't': 0}] + [
            {'type': 'time', 't': t, 'delta': 5, 'muted': False, 'visible': True, 'conscious': True}
            for t in range(5, 55, 5)])
        stats = self.store.stats('a', stamp('2026-11-10'), stamp('2026-11-11'), now=self.now)
        m = stats['metrics']
        self.assertEqual((m['opens'], m['plays'], m['conscious']), (2, 1, 1))
        self.assertEqual((m['previews'], m['preview_heard']), (2, 1))
        self.assertEqual(stats['charts']['retention']['sample_size'], 1)
        self.assertEqual(m['median_watch_seconds'], 50)
        self.assertEqual(analytics_store._summary(self.state('never-tapped'))[:2], (0, None))
        self.assertEqual(analytics_store._summary(self.state('tapped'))[:2], (1, 5))

    def test_events_without_the_flag_keep_the_old_meaning(self):
        self.add('old-client', [{'type': 'page'}, {'type': 'duration', 't': 100}, {'type': 'play', 'conscious': False},
                                {'type': 'time', 't': 10, 'delta': 10, 'muted': True, 'visible': True, 'conscious': False}])
        m = self.store.stats('a', stamp('2026-11-10'), stamp('2026-11-11'), now=self.now)['metrics']
        self.assertEqual((m['plays'], m['previews'], m['median_depth_pct']), (1, 0, 10))

    def test_collector_accepts_only_a_boolean_preview(self):
        app = server.App.__new__(server.App)
        ok = {'seq': 3, 'type': 'time', 't': 5, 'delta': 5, 'muted': True, 'preview': True}
        self.assertEqual(app.validate_event(dict(ok)), ok)
        for bad in ('yes', 1, None):
            with self.assertRaises(server.Reject):
                app.validate_event(dict(ok, preview=bad))

    def test_archiving_into_a_rollup_from_an_older_release(self):
        old = [{'type': 'page'}, {'type': 'duration', 't': 100}, {'type': 'play', 'conscious': False},
               {'type': 'time', 't': 10, 'delta': 10, 'muted': False, 'visible': True, 'conscious': False}]
        self.store.ingest('a', 'before', False, [dict(seq=i + 1, **e) for i, e in enumerate(old)], self.now + 60)
        self.store.cleanup(now=self.now + 120)
        # A V3.7 rollup has no preview counters.
        row = self.store._c.execute("SELECT rowid, data FROM vsl_daily WHERE offer='a'").fetchone()
        data = json.loads(row[1]); data.pop('previews'); data.pop('preview_heard'); data.pop('continued')
        with self.store._c:
            self.store._c.execute('UPDATE vsl_daily SET data=? WHERE rowid=?', (json.dumps(data), row[0]))
        self.store.ingest('a', 'after', False, [dict(seq=i + 1, **e) for i, e in enumerate(self.teaser(20))], self.now + 60)
        self.store.cleanup(now=self.now + 120)
        m = self.store.stats('a', stamp('2026-11-10'), stamp('2026-11-11'), now=self.now + 120)['metrics']
        self.assertEqual((m['opens'], m['plays'], m['previews'], m['preview_heard']), (2, 1, 1, 0))


class ContinueV39(PreviewV38):
    """A muted lead-in that runs into sound counts; a resumed mid-video view is not a new viewer."""
    def sound(self, a, b, duration=None):
        return [{'type': 'time', 't': t, 'delta': 5, 'muted': False, 'visible': True, 'conscious': True}
                for t in range(a + 5, b + 1, 5)]

    def stats(self):
        return self.store.stats('a', stamp('2026-11-10'), stamp('2026-11-11'), now=self.now)

    def test_sound_turned_on_without_a_restart_keeps_the_muted_start(self):
        self.add('unmuted-in-place', self.teaser(15) + [{'type': 'play', 'conscious': True}] + self.sound(15, 100))
        s = self.stats(); m = s['metrics']
        self.assertEqual((m['plays'], m['continued'], m['median_watch_seconds']), (1, 0, 100))
        self.assertEqual(s['charts']['retention']['points'][0]['viewers'], 1)
        self.assertEqual(analytics_store._summary(self.state('unmuted-in-place'))[:2], (1, 11))

    def test_a_long_muted_teaser_before_a_restart_is_not_watching(self):
        self.add('restart', self.teaser(60) + [{'type': 'play', 'conscious': True}, {'type': 'seek', 't': 0}] + self.sound(0, 20))
        self.assertEqual(self.stats()['metrics']['median_watch_seconds'], 20)

    def resumed(self, a, b, duration=1271, ended=False):
        ev = [{'type': 'page'}, {'type': 'duration', 't': duration}, {'type': 'play', 'conscious': True},
              {'type': 'seek', 't': a}] + self.sound(a, b)
        return ev + ([{'type': 'ended', 't': duration}] if ended else [])

    def test_a_resumed_view_is_a_play_but_not_a_new_viewer_mid_video(self):
        self.add('first-visit', [{'type': 'page'}, {'type': 'duration', 't': 1271}, {'type': 'play', 'conscious': True}] + self.sound(0, 590) + [{'type': 'leave'}])
        self.add('came-back', self.resumed(590, 700) + [{'type': 'leave'}])
        s = self.stats(); m = s['metrics']
        self.assertEqual((m['opens'], m['plays'], m['continued'], m['completions']), (2, 2, 1, 0))
        self.assertEqual(s['charts']['retention']['sample_size'], 1)
        self.assertEqual(s['charts']['exits']['sample_size'], 1)
        self.assertEqual(m['median_watch_seconds'], 590)
        self.assertEqual(m['watch_seconds'], 700)
        # lead attribution: the returning visitor reached 700 s of 1271 s
        self.assertEqual(analytics_store._summary(self.state('came-back'))[:3], (1, 55, 0))

    def test_a_resumed_view_that_reaches_the_end_is_a_completion(self):
        self.add('finished-later', self.resumed(1200, 1270, ended=True))
        m = self.stats()['metrics']
        self.assertEqual((m['continued'], m['completions']), (1, 1))
        self.assertEqual(analytics_store._summary(self.state('finished-later'))[2], 1)

    def test_short_offsets_and_sessions_stored_before_v39_are_not_continuations(self):
        self.add('late-first-sample', [{'type': 'page'}, {'type': 'duration', 't': 1271}, {'type': 'play'}] + self.sound(5, 60))
        self.add('v381', self.teaser(15) + [{'type': 'play', 'conscious': True}] + self.sound(15, 100))
        state = self.state('v381'); p = analytics_store._primary(state); del p['preview_iv']
        p['intervals'] = [[150, 1000]]  # V3.8.1 dropped the muted lead-in
        self.assertFalse(analytics_store._view(p)[1])
        self.assertEqual(self.stats()['metrics']['continued'], 0)
