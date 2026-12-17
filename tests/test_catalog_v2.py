"""V2 source opt-in and incremental inventory. Synthetic local files only."""
import json
import os
import pathlib
import shutil
import stat
import sys
import tempfile
import unittest
import threading
import time
from types import SimpleNamespace
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tools'))
import catalog
import catalog_sync

INCLUDE = '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>'


def offer(folder='new', oid=10801):
    return {'id': oid, 'name': 'Exact title', 'state': 'active',
            'offer_type': 'local', 'action_options': {'folder': folder},
            'local_path': '/lander/%s/index.php' % folder}


class CatalogV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, body, folder='new'):
        path = self.root / folder / 'index.php'
        path.parent.mkdir(exist_ok=True)
        path.write_text(body, encoding='utf-8')
        return path

    def resolve(self, body):
        self.write(body)
        return catalog.generate_registry([offer()], self.root)

    def test_late_include_accepts_unrecognized_dynamic_native_source(self):
        row = self.resolve('x' * 9000 + INCLUDE + '<script>loadNativeFromApi()</script>')['registered'].get('new')
        self.assertIsNotNone(row, 'canonical include anywhere opts in')
        self.assertEqual(row['offer_id'], 10801)
        self.assertTrue(row['nativeMedia'])

    def test_bunny_url_does_not_opt_in_without_actual_canonical_php_include(self):
        body = '<iframe src="https://player.mediadelivery.net/embed/777416/0123abcd-4567-489a-9abc-def012345678"></iframe>'
        self.assertEqual(self.resolve(body)['registered'], {})

    def test_comments_strings_sample_heredoc_and_wrong_path_do_not_opt_in(self):
        for body in ('<!-- ' + INCLUDE + ' -->',
                     '<?php // include "/opt/keitaro-vsl/current/include.php"; ?>',
                     '<?php /* include "/opt/keitaro-vsl/current/include.php"; */ ?>',
                     '<?php # include "/opt/keitaro-vsl/current/include.php"; ?>',
                     '<?php echo \'include "/opt/keitaro-vsl/current/include.php";\'; ?>',
                     '<?php $x = <<<CODE\ninclude "/opt/keitaro-vsl/current/include.php";\nCODE; ?>',
                     '<?php @include "/etc/keitaro-vsl/include.php"; ?>',
                     '<?php include "/opt/keitaro-vsl/current/include.php" . ".sample"; ?>',
                     '<?php include "/opt/keitaro-vsl/current/include.php.sample"; ?>'):
            with self.subTest(body=body):
                self.assertEqual(self.resolve(body)['registered'], {})

    def test_php_include_variations_are_live_opt_in(self):
        for body in (INCLUDE, "<?php require_once('/opt/keitaro-vsl/current/include.php'); ?>",
                     "<?php /*before*/ @include_once /*between*/ '/opt/keitaro-vsl/current/include.php'; ?>",
                     "<?php include('/opt/keitaro-vsl/current/include.php') ?>"):
            with self.subTest(body=body):
                self.assertIn('new', self.resolve(body)['registered'])

    def test_multiple_or_non_bunny_sources_are_informational(self):
        result = self.resolve(INCLUDE + '<video src="dynamic.m3u8"></video><video src="other.mp4"></video>')
        self.assertIn('new', result['registered'])

    def test_classifier_html_error_does_not_revoke_explicit_opt_in(self):
        self.assertIn('new', self.resolve(INCLUDE + '<![unrecognized[markup]]>')['registered'])

    def test_inventory_reads_only_changed_index_and_discovers_new_late_include(self):
        path = self.write('x' * 2048 + INCLUDE)
        inventory = catalog.FolderInventory()
        with mock.patch.object(catalog, '_read_bounded', wraps=catalog._read_bounded) as reads:
            a = catalog.generate_registry([offer()], self.root, inventory=inventory)
            count = reads.call_count
            b = catalog.generate_registry([offer()], self.root, inventory=inventory)
            self.assertEqual(a, b)
            self.assertEqual(reads.call_count, count)
            self.write('x' * 2049 + INCLUDE)
            catalog.generate_registry([offer()], self.root, inventory=inventory)
            self.assertGreater(reads.call_count, count)
        self.assertTrue(path.exists())

    def test_inventory_does_not_make_identity_ambiguity_or_revocation_stale(self):
        self.write(INCLUDE)
        inventory = catalog.FolderInventory()
        self.assertIn('new', catalog.generate_registry([offer()], self.root, inventory=inventory)['registered'])
        dup = catalog.generate_registry([offer(), offer('other')], self.root, inventory=inventory)
        self.assertEqual(dup['registered'], {})
        absent = catalog.generate_registry([], self.root, existing={'new': {'offer_id': 10801}}, inventory=inventory)
        self.assertEqual(absent['registered'], {})

    def test_inventory_rejects_symlink_and_oversize_replacements(self):
        path = self.write(INCLUDE)
        inventory = catalog.FolderInventory()
        catalog.generate_registry([offer()], self.root, inventory=inventory)
        self.write(INCLUDE + 'x' * catalog.MAX_INDEX_BYTES)
        self.assertEqual(catalog.generate_registry([offer()], self.root, inventory=inventory)['registered'], {})

    def test_inspectable_does_not_assume_include_in_prefix(self):
        self.write('x' * 9000 + INCLUDE)
        self.assertIn('new', catalog_sync.inspectable_folders([offer()], [self.root], {}))

    def test_known27_bindings_remain_exact_and_ledger_never_reuses_ids(self):
        offers = []
        existing = {}
        for i in range(27):
            folder = 'known%d' % i
            self.write(INCLUDE + '<video data-source="runtime"></video>', folder)
            offers.append(offer(folder, 10700 + i))
            existing[folder] = {'offer_id': 10700 + i, 'duration': 123}
        result = catalog.generate_registry(offers, self.root, existing=existing)
        self.assertEqual(len(result['registered']), 27)
        ledger = catalog._seed_ledger({}, existing)
        catalog._apply_ledger(result, ledger)
        self.assertEqual({k: v['offer_id'] for k, v in result['registered'].items()},
                         {k: v['offer_id'] for k, v in existing.items()})
        self.write(INCLUDE, 'renamed')
        reuse = catalog.generate_registry([offer('renamed', 10700)], self.root)
        catalog._apply_ledger(reuse, ledger)
        self.assertEqual(reuse['registered'], {})
        self.assertEqual(reuse['unattributed']['renamed'], 'identity_conflict')
        changed = catalog.generate_registry([offer('known0', 99999)], self.root)
        catalog._apply_ledger(changed, ledger)
        self.assertEqual(changed['registered'], {})

    def test_php_include_method_sample_does_not_opt_in(self):
        self.assertEqual(self.resolve("<?php Example::include('/opt/keitaro-vsl/current/include.php'); ?>")['registered'], {})

    def test_unchanged_daemon_scan_does_not_rewrite_identical_protected_outputs(self):
        self.write(INCLUDE)
        rows = catalog.generate_registry([offer()], self.root)['registered']
        config, projection, registry, ledger = [self.root / name for name in ('config.json', 'client.json', 'registry.json', 'ledger.json')]
        config.write_text(json.dumps({'registry': rows, 'token_secret': 'ab' * 32}))
        projection.write_text(json.dumps({'registry': rows, 'token_secret': 'ab' * 32}))
        registry.write_text(json.dumps(rows))
        ledger.write_text(json.dumps({'folder_to_id': {'new': 10801}, 'id_to_folder': {'10801': 'new'}}))
        with mock.patch.object(catalog, '_prepare_json', side_effect=AssertionError('unchanged publication must not write')):
            result = catalog.refresh([offer()], self.root, config, projection,
                                     registry_path=registry, ledger_path=ledger, skip_unchanged=True)
        self.assertEqual(result['registered'], 1)

    def test_thousand_attached_offers_use_no_source_reads_on_unchanged_scan(self):
        offers = []
        for i in range(1001):
            folder = 'scale%d' % i
            self.write(INCLUDE, folder)
            offers.append(offer(folder, 20000 + i))
        inventory = catalog.FolderInventory()
        result = catalog.generate_registry(offers, self.root, inventory=inventory)
        self.assertEqual(len(result['registered']), 1001)
        with mock.patch.object(catalog, '_read_bounded', wraps=catalog._read_bounded) as reads:
            again = catalog.generate_registry(offers, self.root, inventory=inventory)
        self.assertEqual(again, result)
        reads.assert_not_called()

    @unittest.skipUnless(os.name == 'posix', 'POSIX links/FIFOs required')
    def test_cached_folder_index_parent_root_symlinks_and_fifo_fail_closed(self):
        path = self.write(INCLUDE)
        inventory = catalog.FolderInventory()
        catalog.generate_registry([offer()], self.root, inventory=inventory)
        outside = self.root / 'outside.php'
        outside.write_text(INCLUDE)
        path.unlink()
        path.symlink_to(outside)
        result = catalog.generate_registry([offer()], self.root, inventory=inventory)
        self.assertEqual(result['registered'], {})
        self.assertEqual(result['unattributed']['new'], 'symlink_index')
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(catalog.generate_registry([offer()], self.root, inventory=inventory)['registered'], {})
        path.unlink()
        path.parent.rmdir()
        external_dir = self.root / 'external'
        external_dir.mkdir()
        (external_dir / 'index.php').write_text(INCLUDE)
        path.parent.symlink_to(external_dir, target_is_directory=True)
        self.assertEqual(catalog.generate_registry([offer()], self.root, inventory=inventory)['registered'], {})


@unittest.skipUnless(os.name == 'posix' and (not hasattr(os, 'geteuid') or os.geteuid() != 0 or shutil.which('setfacl')),
                     'POSIX publication and root setfacl required')
class PublicationV2Tests(unittest.TestCase):
    setUp = CatalogV2Tests.setUp
    tearDown = CatalogV2Tests.tearDown
    write = CatalogV2Tests.write

    def test_atomic_publication_preserves_modes_secrets_and_rejects_id_reuse(self):
        self.write(INCLUDE)
        config = self.root / 'config.json'
        projection = self.root / 'client.json'
        registry = self.root / 'registry.json'
        ledger = self.root / 'ledger.json'
        config.write_text(json.dumps({'registry': {}, 'token_secret': 'ab' * 32,
                                      'cookie_secret': 'private-cookie'}))
        config.chmod(0o640)
        prior = os.umask(0o077)
        try:
            catalog.refresh([offer()], self.root, config, projection,
                            registry_path=registry, ledger_path=ledger)
        finally:
            os.umask(prior)
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(registry.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        self.assertNotIn('private-cookie', projection.read_text())
        before = [p.read_bytes() for p in (config, projection, registry)]
        prepare = catalog._prepare_json
        def fail_projection(path, *args, **kwargs):
            if pathlib.Path(path) == projection:
                raise RuntimeError('injected preparation failure')
            return prepare(path, *args, **kwargs)
        with mock.patch.object(catalog, '_prepare_json', side_effect=fail_projection):
            with self.assertRaises(RuntimeError):
                catalog.refresh([], self.root, config, projection,
                                registry_path=registry, ledger_path=ledger)
        self.assertEqual(before, [p.read_bytes() for p in (config, projection, registry)])
        self.write(INCLUDE, 'reuse')
        catalog.refresh([offer('reuse')], self.root, config, projection,
                        registry_path=registry, ledger_path=ledger)
        self.assertEqual(json.loads(registry.read_text()), {})


class DaemonV2Tests(unittest.TestCase):
    setUp = CatalogV2Tests.setUp
    tearDown = CatalogV2Tests.tearDown
    write = CatalogV2Tests.write
    def daemon(self, fetch):
        self.clock = [100.0]
        config = self.root / 'config.json'
        config.write_text(json.dumps({'registry': {}, 'token_secret': 'ab' * 32}))
        args = SimpleNamespace(root=str(self.root), config=str(config),
                               projection=str(self.root / 'client.json'),
                               registry=str(self.root / 'registry.json'),
                               ledger=str(self.root / 'ledger.json'),
                               credentials=None, offers_file=None, interval=60)
        def publish(offers, roots, path, projection, **kwargs):
            result = catalog.generate_registry(offers, roots, inventory=kwargs['inventory'])
            config.write_text(json.dumps({'registry': result['registered']}))
            return {k: len(v) for k, v in result.items()}
        patcher = mock.patch.object(catalog, 'refresh', side_effect=publish)
        patcher.start()
        self.addCleanup(patcher.stop)
        obj = catalog_sync.CatalogDaemon(args, metadata_fetch=fetch, now=lambda: self.clock[0])
        self.addCleanup(obj.close)
        return obj

    def collect(self, daemon):
        deadline = time.monotonic() + 1
        while daemon.metadata_busy and time.monotonic() < deadline:
            time.sleep(.005)
        daemon.cycle()

    def test_cached_metadata_discovers_new_no_visitor_include_on_next_stat_pass(self):
        self.write('<video id="dynamic"></video>')
        fetch = mock.Mock(return_value=[offer()])
        daemon = self.daemon(fetch)
        daemon.cycle()
        self.collect(daemon)
        self.assertEqual(daemon.broker.registry, {})
        self.write('x' * 9999 + INCLUDE)
        self.clock[0] += catalog_sync.SCAN_SECONDS  # periodic stat pass, no visitor needed
        daemon.cycle()
        self.assertIn('new', daemon.broker.registry)
        fetch.assert_called_once()

    def test_forced_unknown_refresh_is_immediate_and_debounced_two_seconds(self):
        self.write(INCLUDE)
        fetch = mock.Mock(return_value=[offer()])
        daemon = self.daemon(fetch)
        daemon.cycle()
        self.collect(daemon)
        daemon.broker.handle({'op': 'refresh', 'folder': 'unknown'})
        daemon.cycle()
        self.collect(daemon)
        self.assertEqual(fetch.call_count, 2)
        self.clock[0] += .5
        daemon.broker.handle({'op': 'refresh', 'folder': 'unknown'})
        daemon.cycle()
        self.assertEqual(fetch.call_count, 2)
        self.clock[0] += 1.5
        daemon.cycle()
        self.collect(daemon)
        self.assertEqual(fetch.call_count, 3)

    def test_slow_metadata_api_does_not_block_cached_folder_stat_scan(self):
        self.write('plain')
        release = threading.Event()
        calls = []
        def fetch():
            calls.append(1)
            if len(calls) > 1:
                release.wait(2)
            return [offer()]
        daemon = self.daemon(fetch)
        self.addCleanup(release.set)
        daemon.cycle()
        self.collect(daemon)
        self.clock[0] += 60
        daemon.cycle()
        self.assertTrue(daemon.metadata_busy)
        self.write(INCLUDE)
        self.clock[0] += catalog_sync.SCAN_SECONDS
        daemon.cycle()
        self.assertIn('new', daemon.broker.registry)
        release.set()


if __name__ == '__main__':
    unittest.main()
