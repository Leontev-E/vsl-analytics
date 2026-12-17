"""Real SQLite contract checks for compact, session-based analytics."""
import concurrent.futures
import contextlib
import datetime
import importlib.util
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest

BACKEND = pathlib.Path(__file__).resolve().parents[1] / 'backend'
sys.path.insert(0, str(BACKEND))
if importlib.util.find_spec('analytics_store'):
    from analytics_store import AnalyticsStore, MAX_SEQ, StorageLimitError
else:
    AnalyticsStore = None


def stamp(day, hour=0, minute=0, second=0):
    msk = datetime.timezone(datetime.timedelta(hours=3))
    return datetime.datetime.fromisoformat(day).replace(
        hour=hour, minute=minute, second=second, tzinfo=msk).timestamp()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(AnalyticsStore, 'compact analytics store has not been implemented')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / 'analytics.db'
        self.now = stamp('2026-11-09', 12)
        self.store = AnalyticsStore(self.path, now=lambda: self.now)
        self.addCleanup(lambda: self.store.close())

    def add(self, sid, events, test=False, started=None, offer='a'):
        return self.store.ingest(offer, sid, test,
                                [dict(seq=n + 1, **e) for n, e in enumerate(events)],
                                (self.now if started is None else started) + 7200)

    def stats(self, test=False, start='2026-11-09', end='2026-11-10'):
        return self.store.stats('a', stamp(start), stamp(end), test=test, now=self.now)

    def video(self, seconds=10, duration=100):
        ev = [{'type': 'page'}, {'type': 'play', 't': 0}]
        if duration is not None:
            ev.append({'type': 'duration', 't': duration})
        for t in range(10, int(seconds) + 1, 10):
            ev.append({'type': 'time', 't': t, 'delta': 10})
        if seconds % 10:
            ev.append({'type': 'time', 't': seconds, 'delta': seconds % 10})
        return ev

    def test_empty_contract_and_unknown_rates(self):
        result = self.stats()
        self.assertEqual(set(result), {'metrics', 'charts'})
        self.assertEqual(result['metrics']['opens'], 0)
        self.assertIsNone(result['metrics']['play_rate'])
        self.assertIsNone(result['metrics']['completion_rate'])
        self.assertIsNone(result['metrics']['median_depth_pct'])
        self.assertEqual(result['charts']['retention'], {'points': [], 'sample_size': 0})
        self.assertEqual(result['charts']['exits']['bins'], [])
        self.assertIsNone(result['charts']['markers']['form_pct'])

    def test_page_required_and_late_marker_includes_existing_watch(self):
        exp = self.now + 7200
        ev = [{'seq': 2, 'type': 'time', 't': 10, 'delta': 10},
              {'seq': 3, 'type': 'duration', 't': 100}]
        self.store.ingest('a', 'late', False, ev, exp)
        self.assertEqual(self.stats()['metrics']['opens'], 0)
        self.store.ingest('a', 'late', False, [{'seq': 1, 'type': 'page'}], exp)
        metrics = self.stats()['metrics']
        self.assertEqual((metrics['opens'], metrics['plays'], metrics['watch_seconds']), (1, 1, 10))

    def test_seek_overlap_and_replay_do_not_inflate_coverage(self):
        ev = self.video(10) + [{'type': 'seek', 't': 99},
                              {'type': 'time', 't': 10, 'delta': 10},
                              {'type': 'time', 't': 15, 'delta': 10},
                              {'type': 'seek', 't': 2}, {'type': 'leave', 't': 2}]
        self.add('overlap', ev)
        result = self.stats()
        self.assertEqual(result['metrics']['watch_seconds'], 15)
        self.assertEqual(result['metrics']['median_depth_pct'], 15)
        self.assertEqual(result['metrics']['median_exit_pct'], 2)
        self.assertEqual(result['metrics']['completions'], 0)
        self.assertEqual(result['charts']['retention']['points'][0]['viewers'], 1)
        self.assertEqual(result['charts']['retention']['points'][15]['viewers'], 0)
        self.assertEqual(result['charts']['depth']['bins'][15]['count'], 1)

    def test_completion_requires_coverage_and_includes_zero_samples(self):
        self.add('complete', self.video(95) + [{'type': 'ended'}])
        self.add('seek-only', self.video(0) + [{'type': 'seek', 't': 100}, {'type': 'ended'}])
        self.add('not-started', [{'type': 'page'}, {'type': 'duration', 't': 100}])
        r = self.stats()
        self.assertEqual(r['metrics']['plays'], 2)
        self.assertEqual(r['metrics']['completions'], 1)
        self.assertEqual(r['metrics']['completion_rate'], 50)
        self.assertEqual(r['metrics']['ended'], 2)
        self.assertEqual(r['metrics']['median_watch_seconds'], 47.5)
        self.assertEqual(r['metrics']['median_depth_pct'], 47.5)
        self.assertEqual(r['charts']['depth']['sample_size'], 2)

    def test_missing_duration_excludes_percentages_only(self):
        self.add('unknown', self.video(10, None) + [{'type': 'leave', 't': 10}])
        self.add('zero-known', self.video(0))
        r = self.stats()
        self.assertEqual(r['metrics']['plays'], 2)
        self.assertEqual(r['metrics']['median_watch_seconds'], 5)
        self.assertEqual(r['metrics']['median_depth_pct'], 0)
        self.assertEqual(r['charts']['retention']['sample_size'], 1)
        self.assertEqual(r['charts']['depth']['sample_size'], 1)
        self.assertEqual(r['charts']['exits']['sample_size'], 0)

    def test_valid_time_proves_start_but_heartbeat_seek_do_not(self):
        self.add('watch', [{'type': 'page'}, {'type': 'time', 't': 5, 'delta': 5}])
        self.add('seeking', [{'type': 'page'}, {'type': 'seek', 't': 99},
                             {'type': 'heartbeat', 't': 99}])
        self.add('invalid-interval', [{'type': 'page'}, {'type': 'time', 't': 5, 'delta': 20}])
        self.assertEqual(self.stats()['metrics']['plays'], 1)
        self.assertEqual(self.stats()['metrics']['watch_seconds'], 5)

    def test_active_exit_explicit_leave_and_inactivity(self):
        self.add('live', self.video(10))
        self.assertEqual(self.stats()['charts']['exits']['sample_size'], 0)
        self.assertEqual(self.stats()['metrics']['active_sessions'], 1)
        self.now += 80
        self.store.ingest('a', 'live', False, [{'seq': 20, 'type': 'heartbeat', 't': 10}],
                          self.now - 80 + 7200)
        self.now += 80
        self.assertEqual(self.stats()['charts']['exits']['sample_size'], 0)
        self.now += 11
        self.assertEqual(self.stats()['charts']['exits']['sample_size'], 1)
        self.assertEqual(self.stats()['metrics']['active_sessions'], 0)

    def test_out_of_order_events_and_latest_position_are_deterministic(self):
        ev = self.video(10) + [{'type': 'time', 't': 8, 'delta': 3},
                              {'type': 'leave', 't': 8}]
        items = [dict(seq=n + 1, **e) for n, e in enumerate(ev)]
        self.store.ingest('a', 'unordered', False, list(reversed(items)), self.now + 7200)
        r = self.stats()
        self.assertEqual(r['metrics']['watch_seconds'], 10)
        self.assertEqual(r['metrics']['median_exit_pct'], 8)

    def test_heartbeat_does_not_reopen_ended_or_left_session_in_any_delivery_order(self):
        for terminal in ('ended', 'leave'):
            for reverse in (False, True):
                with self.subTest(terminal=terminal, reverse=reverse):
                    offer = terminal + str(reverse)
                    events = [{'seq': 1, 'type': 'page'}, {'seq': 2, 'type': 'play', 't': 0},
                              {'seq': 3, 'type': 'duration', 't': 100},
                              # watched from the start (a view starting at 90% is a continuation)
                              {'seq': 4, 'type': 'time', 't': 10, 'delta': 10},
                              {'seq': 5, 'type': terminal, 't': 100},
                              {'seq': 6, 'type': 'heartbeat', 't': 100}]
                    self.store.ingest(offer, 'terminal', False,
                                      list(reversed(events)) if reverse else events, self.now + 7200)
                    result = self.store.stats(offer, stamp('2026-11-09'), stamp('2026-11-10'))
                    self.assertEqual(result['metrics']['active_sessions'], 0)
                    self.assertEqual(result['charts']['exits']['sample_size'], 1)
                    self.assertEqual(result['metrics']['median_exit_pct'], 100)
                    self.assertEqual(result['metrics']['ended'], int(terminal == 'ended'))

    def test_only_newer_play_or_positive_interval_resumes_terminal_session(self):
        for terminal in ('ended', 'leave'):
            for resume in ({'type': 'play', 't': 0}, {'type': 'time', 't': 1, 'delta': 1}):
                with self.subTest(terminal=terminal, resume=resume['type']):
                    offer = terminal + resume['type']
                    events = [{'seq': 1, 'type': 'page'}, {'seq': 2, 'type': 'play', 't': 0},
                              {'seq': 3, 'type': 'duration', 't': 100},
                              {'seq': 10, 'type': terminal, 't': 100}]
                    self.store.ingest(offer, 'resumed', False, events, self.now + 7200)
                    self.store.ingest(offer, 'resumed', False,
                                      [{'seq': 11, 'type': 'heartbeat', 't': 100},
                                       {'seq': 12, 'type': 'seek', 't': 0},
                                       {'seq': 13, 'type': 'pause', 't': 0}], self.now + 7200)
                    result = self.store.stats(offer, stamp('2026-11-09'), stamp('2026-11-10'))
                    self.assertEqual(result['metrics']['active_sessions'], 0)
                    self.store.ingest(offer, 'resumed', False,
                                      [dict(seq=14, **resume), {'seq': 15, 'type': 'heartbeat', 't': 1}],
                                      self.now + 7200)
                    result = self.store.stats(offer, stamp('2026-11-09'), stamp('2026-11-10'))
                    self.assertEqual(result['metrics']['active_sessions'], 1)
                    self.assertEqual(result['charts']['exits']['sample_size'], 0)

    def test_lower_seq_playback_cannot_unset_later_terminal_state(self):
        for terminal in ('ended', 'leave'):
            with self.subTest(terminal=terminal):
                events = [{'seq': 1, 'type': 'page'}, {'seq': 2, 'type': 'play', 't': 0},
                          {'seq': 3, 'type': 'duration', 't': 100},
                          {'seq': 20, 'type': terminal, 't': 100}]
                self.store.ingest(terminal, 'late', False, events, self.now + 7200)
                self.store.ingest(terminal, 'late', False,
                                  [{'seq': 19, 'type': 'time', 't': 10, 'delta': 10},
                                   {'seq': 18, 'type': 'play', 't': 0},
                                   {'seq': 17, 'type': 'heartbeat', 't': 10}], self.now + 7200)
                result = self.store.stats(terminal, stamp('2026-11-09'), stamp('2026-11-10'))
                self.assertEqual(result['metrics']['active_sessions'], 0)
                self.assertEqual(result['charts']['exits']['sample_size'], 1)

    def test_form_once_with_actual_position_and_test_cohort_immutable(self):
        ev = self.video(10) + [{'type': 'form_visible', 't': 75}, {'type': 'form_visible', 't': 80}]
        self.add('cohort', ev, test=True)
        repeat = self.add('cohort', ev, test=False)
        self.assertEqual(repeat, {'accepted': 0, 'duplicates': len(ev)})
        self.store.ingest('a', 'cohort', False, [{'seq': 50, 'type': 'form_focus'}], self.now + 7200)
        self.assertEqual(self.stats()['metrics']['opens'], 0)
        r = self.stats(test=True)
        self.assertEqual(r['metrics']['form_views'], 1)
        self.assertEqual(r['metrics']['form_rate'], 100)
        self.assertEqual(r['charts']['markers']['form_pct'], 75)

    def test_primary_video_does_not_concatenate_other_players(self):
        self.add('players', self.video(10) + [
            {'type': 'play', 'player': 1}, {'type': 'duration', 'player': 1, 't': 10},
            {'type': 'time', 'player': 1, 't': 10, 'delta': 10}])
        r = self.stats()['metrics']
        self.assertEqual((r['watch_seconds'], r['median_depth_pct'], r['median_duration']), (10, 10, 100))

    def test_seq_upper_bound_and_atomic_invalid_batch(self):
        self.assertEqual(MAX_SEQ, 4096)
        self.store.ingest('a', 'seq', False, [{'seq': 4096, 'type': 'page'}], self.now + 7200)
        with self.assertRaises(ValueError):
            self.store.ingest('a', 'bad', False, [{'seq': 1, 'type': 'page'},
                                                {'seq': 4097, 'type': 'play'}], self.now + 7200)
        with self.assertRaises(ValueError):
            self.store.ingest('a', 'bad', False, [{'seq': True, 'type': 'page'}], self.now + 7200)
        self.assertEqual(self.stats()['metrics']['opens'], 1)

    def test_thousands_events_keep_one_compact_state_no_raw_rows(self):
        ev = [{'seq': 1, 'type': 'page'}, {'seq': 2, 'type': 'play'}]
        ev += [{'seq': n, 'type': 'time', 't': 10, 'delta': 10} for n in range(3, 4097)]
        self.store.ingest('a', 'compact', False, ev, self.now + 7200)
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            self.assertEqual(c.execute('SELECT count(*) FROM vsl_active').fetchone()[0], 1)
            state, bitmap = c.execute('SELECT state,seen FROM vsl_active').fetchone()
            self.assertLess(len(state), 1800)
            self.assertEqual(len(bitmap), 512)
            if c.execute("SELECT name FROM sqlite_master WHERE name='events'").fetchone():
                self.assertEqual(c.execute('SELECT count(*) FROM events').fetchone()[0], 0)
        self.assertEqual(self.stats()['metrics']['watch_seconds'], 10)

    def test_concurrent_duplicate_ingest_is_durable_once(self):
        ev = [dict(seq=n + 1, **e) for n, e in enumerate(self.video(10))]
        def submit(_):
            return self.store.ingest('a', 'racing', False, ev, self.now + 7200)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            out = list(pool.map(submit, range(24)))
        self.assertEqual(sum(r['accepted'] for r in out), len(ev))
        self.assertEqual(self.stats()['metrics']['opens'], 1)
        self.store.close()
        self.store = AnalyticsStore(self.path, now=lambda: self.now)
        self.assertEqual(submit(0)['accepted'], 0)

    def test_expiry_finalizes_once_and_deletes_state_in_same_transaction(self):
        self.add('expired', self.video(10))
        self.now += 7201
        self.store.cleanup()
        self.store.cleanup()
        r = self.stats()
        self.assertEqual(r['metrics']['watch_seconds'], 10)
        self.assertEqual(r['charts']['exits']['sample_size'], 1)
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            self.assertEqual(c.execute('SELECT count(*) FROM vsl_active').fetchone()[0], 0)
            self.assertEqual(c.execute('SELECT count(*) FROM vsl_daily').fetchone()[0], 1)
        self.store.close()
        self.store = AnalyticsStore(self.path, now=lambda: self.now)
        self.assertEqual(self.stats()['metrics']['opens'], 1)
        with self.assertRaises(ValueError):
            self.store.ingest('a', 'expired', False, [{'seq': 1, 'type': 'page'}], self.now - 1)

    def test_weighted_medians_across_unequal_archived_days_and_active(self):
        self.now = stamp('2026-11-07', 12)
        for n in range(3):
            self.add('small-' + str(n), self.video(10))
        self.now = stamp('2026-11-08', 12)
        self.store.cleanup()
        self.add('large', self.video(90))
        self.now = stamp('2026-11-09', 12)
        self.store.cleanup()
        self.add('active', self.video(90))
        r = self.stats(start='2026-11-07')
        self.assertEqual(r['metrics']['median_watch_seconds'], 10)
        self.assertEqual(r['metrics']['median_depth_pct'], 10)
        self.assertEqual(r['charts']['depth']['sample_size'], 5)
        self.assertEqual([p['plays'] for p in r['charts']['daily']['points']], [3, 1, 1])

    def test_msk_day_uses_token_start_even_after_midnight_delivery(self):
        self.now = stamp('2026-11-10', 0, 1)
        self.add('boundary', self.video(10), started=stamp('2026-11-09', 23, 59))
        self.assertEqual(self.stats()['metrics']['opens'], 1)
        self.assertEqual(self.stats(start='2026-11-10', end='2026-11-11')['metrics']['opens'], 0)
        self.now += 7201
        self.store.cleanup()
        self.assertEqual(self.stats()['metrics']['opens'], 1)

    def test_catalog_counts_only_requested_keys_cohort_and_page_markers(self):
        self.add('a-open', self.video(10))
        self.add('b-open', [{'type': 'page'}], offer='b')
        self.add('b-orphan', [{'type': 'play'}], offer='b')
        self.add('test', self.video(10), test=True)
        keys = ['a', 'b'] + ['missing-' + str(i) for i in range(1100)]
        r = self.store.catalog(keys, stamp('2026-11-09'), stamp('2026-11-10'))
        self.assertEqual(len(r), len(keys))
        self.assertEqual(r['a'], {'opens': 1, 'plays': 1, 'last_seen': self.now})
        self.assertEqual(r['b']['plays'], 0)
        self.assertEqual(r['missing-0'], {'opens': 0, 'plays': 0, 'last_seen': None})

    def test_retention_is_30_msk_calendar_days(self):
        self.now = stamp('2026-10-10', 12)
        self.add('old', self.video(10))
        self.now = stamp('2026-10-11', 12)
        self.add('keep', self.video(10))
        self.now = stamp('2026-11-09', 12)
        self.store.cleanup()
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            days = [r[0] for r in c.execute('SELECT day FROM vsl_daily ORDER BY day')]
        self.assertEqual(days, ['2026-10-11'])

    def test_storage_limit_rejects_new_write_but_allows_duplicate_ack(self):
        self.add('existing', self.video(10))
        self.store.max_db_bytes = 1
        self.assertEqual(self.add('existing', self.video(10))['accepted'], 0)
        with self.assertRaises(StorageLimitError):
            self.add('new', self.video(10))
        self.assertEqual(self.stats()['metrics']['opens'], 1)

    def test_active_capacity_rejects_new_session_without_evicting_existing(self):
        self.store.max_active_sessions = 1
        self.add('existing', self.video(10))
        with self.assertRaises(StorageLimitError):
            self.add('new', self.video(10))
        self.assertEqual(self.add('existing', self.video(10))['accepted'], 0)
        self.assertEqual(self.stats()['metrics']['opens'], 1)

    def test_supplementary_form_counts_are_once_per_session_and_archived(self):
        self.add('forms', self.video(10) + [{'type': typ} for typ in
                 ('form_dom', 'form_dom', 'form_visible', 'form_focus', 'form_submit', 'form_submit')])
        self.now += 7201
        self.store.cleanup()
        metrics = self.stats()['metrics']
        self.assertEqual([metrics.get(k) for k in ('form_dom', 'form_visible', 'form_focus', 'form_submit')], [1, 1, 1, 1])

    def test_fallback_player_and_quantized_even_medians(self):
        self.add('fallback', [{'type': 'page'}, {'type': 'play', 'player': 2, 't': 0},
                             {'type': 'duration', 'player': 2, 't': 100},
                             {'type': 'time', 'player': 2, 't': 1.1, 'delta': 1.1}])
        self.add('zero', self.video(0))
        metrics = self.stats()['metrics']
        self.assertEqual(metrics['median_watch_seconds'], .55)
        self.assertEqual(metrics['median_depth_pct'], .55)

    def test_finalization_rolls_back_merge_and_delete_together(self):
        self.add('atomic', self.video(10))
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            c.execute("CREATE TRIGGER fail_archive BEFORE DELETE ON vsl_active BEGIN SELECT RAISE(ABORT,'injected'); END")
        self.now += 7201
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.cleanup()
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            self.assertEqual(c.execute('SELECT count(*) FROM vsl_active').fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT count(*) FROM vsl_daily').fetchone()[0], 0)
            c.execute('DROP TRIGGER fail_archive')
        self.store.cleanup()
        self.assertEqual(self.stats()['metrics']['opens'], 1)


class MigrationTests(StoreTests):
    # This subclass runs the same contract against a pre-existing legacy schema.
    def setUp(self):
        super().setUp()
        self.store.close()
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            c.execute('CREATE TABLE events (offer TEXT,sid TEXT,test INTEGER,seq INTEGER,type TEXT,player INTEGER,form INTEGER,t REAL,delta REAL,muted INTEGER,visible INTEGER,conscious INTEGER,created INTEGER,PRIMARY KEY(offer,sid,seq))')
            c.execute("DELETE FROM vsl_meta WHERE key LIKE 'legacy_%'")
        self.store = AnalyticsStore(self.path, now=lambda: self.now)

    def test_legacy_migration_preserves_rows_dedup_and_historical_metrics(self):
        self.store.close()
        old = stamp('2026-11-08', 12)
        rows = [('a', 'old', 0, n + 1, e['type'], 0, 0, e.get('t'), e.get('delta'),
                 None, None, None, old) for n, e in enumerate(self.video(10))]
        rows += [('a', 'current', 1, 1, 'page', 0, 0, None, None, None, None, None, self.now),
                 ('a', 'current', 1, 2, 'play', 0, 0, 0, None, None, None, 1, self.now)]
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            c.executemany('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', rows)
            c.execute("DELETE FROM vsl_meta WHERE key LIKE 'legacy_%'")
            before = c.execute('SELECT * FROM events ORDER BY offer,sid,seq').fetchall()
        self.store = AnalyticsStore(self.path, now=lambda: self.now)
        self.assertEqual(self.stats(start='2026-11-08')['metrics']['watch_seconds'], 10)
        out = self.store.ingest('a', 'current', False, [{'seq': 1, 'type': 'page'},
                                                     {'seq': 2, 'type': 'play'}], self.now + 7200)
        self.assertEqual(out, {'accepted': 0, 'duplicates': 2})
        self.assertEqual(self.stats(test=True)['metrics']['conscious'], 1)
        self.store.close()
        self.store = AnalyticsStore(self.path, now=lambda: self.now)
        self.store.cleanup()
        self.assertEqual(self.stats(start='2026-11-08')['metrics']['opens'], 1)
        with contextlib.closing(sqlite3.connect(self.path)) as c, c:
            self.assertEqual(c.execute('SELECT * FROM events ORDER BY offer,sid,seq').fetchall(), before)


if __name__ == '__main__':
    unittest.main()
