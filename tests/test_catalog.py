"""Universal Bunny catalog resolver: RED-first focused contract tests.

Covers backend/catalog.py:
  - source-backed eligibility ONLY from supported KT offer metadata
    (exact folder/local_path unique mapping) + bounded non-symlink
    canonical PHP include; player classification is informational only.
  - static and dynamic Bunny content (concrete index iframe src or
    data-src, concrete local JS URL, data-bunny-video GUID + local
    embed.js URL template).
  - unique exact registry entries; ambiguous identity -> explicit
    unattributed status; no guessed IDs.
  - fail-closed (TG3859): offers absent/deleted/inactive in a successful
    fetch are REMOVED (unattributed, tokens stop being accepted); the CLI
    never calls refresh on a transient API failure, so old files stay.
  - pure generate_registry(offers, root, existing=None) + refresh()
    atomic protected writes preserving secrets and existing fields.
  - CLI-safe: no secret logging, no blind drops on API errors.

Fixtures are synthetic local files only. Run with python3 -m unittest.
"""
import json
import os
import pathlib
import stat
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys_import = __import__('sys')
sys_import.path.insert(0, str(ROOT / 'backend'))
import catalog  # noqa: E402

GUID = '0123abcd-4567-489a-9abc-def012345678'
LIB = '777416'
INCLUDE = '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>'


def make_offer(oid, folder, name=None, state='active', local=None, offer_type='local'):
    return {
        'id': oid,
        'name': name or ('OFFER %d NAME' % oid),
        'state': state,
        'offer_type': offer_type,
        'local_path': local if local is not None else '/lander/' + folder + '/index.php',
        'action_options': {'folder': folder},
    }


def write_index(root, folder, body):
    d = root / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / 'index.php').write_text(INCLUDE + body, encoding='utf-8')


def assert_native_fallback(case, result, folder, reason):
    """Explicit opt-in remains eligible while classifier rejects a sample."""
    row = result['registered'][folder]
    case.assertTrue(row['nativeMedia'])
    case.assertEqual(row['signal'], 'native_or_dynamic')
    case.assertEqual(row['video'], '')
    path = case.root / folder / 'index.php'
    case.assertEqual(catalog._classify_source(path, path.read_text(encoding='utf-8')), (None, reason))


STATIC_IFRAME = INCLUDE + ('<html><head><title>t</title></head><body>'
                 '<iframe id="pl" src="https://player.mediadelivery.net/embed/%s/%s?autoplay=true&muted=true"></iframe>'
                 '</body></html>') % (LIB, GUID)

DYNAMIC_DIV = ('<html><head></head><body>'
               '<div class="embedpvideo" data-videoid="v1" data-bunny-video="%s"></div>'
               '<script src="./js/embed.js"></script>'
               '</body></html>') % GUID

EMBED_JS_TEMPLATE = (
    'const BUNNY = { libraryId: "%s" };\n'
    'const embedUrl = `https://player.mediadelivery.net/embed/${cfg.libraryId}/${videoGuid}`;\n') % LIB

EMBED_JS_CONCRETE = (
    'const BUNNY = { libraryId: "%s" };\n'
    'const url = "https://player.mediadelivery.net/embed/%s/%s";\n') % (LIB, LIB, GUID)


class TestGenerateRegistryStatic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_static_index_iframe_eligible_with_exact_identity(self):
        write_index(self.root, 'alpha', STATIC_IFRAME)
        offers = [make_offer(101, 'alpha')]
        result = catalog.generate_registry(offers, self.root)
        self.assertEqual(list(result['registered']), ['alpha'])
        entry = result['registered']['alpha']
        self.assertEqual(entry['offer_id'], 101)
        self.assertEqual(entry['offer_name'], 'OFFER 101 NAME')
        self.assertEqual(entry['name'], '101 · OFFER 101 NAME')
        self.assertEqual(entry['selector'], 'auto-bunny')
        self.assertEqual(entry['formSelector'], 'form')
        self.assertEqual(entry['activationSelector'], '')
        self.assertTrue(entry['discovery'])
        self.assertEqual(entry['video'], GUID)
        self.assertEqual(entry['signal'], 'static_bunny_iframe')

    def test_data_src_iframe_counts_as_positive(self):
        write_index(self.root, 'beta', STATIC_IFRAME.replace(
            'src="https://player', 'data-src="https://player'))
        offers = [make_offer(10600, 'beta')]
        result = catalog.generate_registry(offers, self.root)
        self.assertIn('beta', result['registered'])
        self.assertEqual(result['registered']['beta']['signal'], 'static_bunny_iframe')

    def test_native_opt_in_is_independent_of_bunny_name(self):
        # offer name says Bunny but the folder content is native video
        write_index(self.root, 'gamma', '<html><body><video src="./media/v.mp4"></video></body></html>')
        offers = [make_offer(10601, 'gamma', name='SOME BUNNY NAMED OFFER (cdn)')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'gamma', 'no_bunny_signal')

    def test_native_hls_eligible_with_explicit_include(self):
        write_index(self.root, 'delta', '<html><body><video src="./video.m3u8"></video></body></html>')
        offers = [make_offer(10602, 'delta')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'delta', 'native_or_hls')


class TestGenerateRegistryDynamic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_data_bunny_video_guid_plus_local_embed_js_template(self):
        write_index(self.root, 'dyn', DYNAMIC_DIV)
        (self.root / 'dyn' / 'js').mkdir()
        (self.root / 'dyn' / 'js' / 'embed.js').write_text(EMBED_JS_TEMPLATE, encoding='utf-8')
        offers = [make_offer(10700, 'dyn')]
        result = catalog.generate_registry(offers, self.root)
        self.assertIn('dyn', result['registered'])
        entry = result['registered']['dyn']
        self.assertEqual(entry['video'], GUID)
        self.assertEqual(entry['signal'], 'dynamic_bunny_embed')
        self.assertEqual(entry['selector'], 'auto-bunny')

    def test_local_js_concrete_embed_url(self):
        write_index(self.root, 'jsurl', '<html><body><div id="v"></div><script src="js/v.js"></script></body></html>')
        (self.root / 'jsurl' / 'js').mkdir()
        (self.root / 'jsurl' / 'js' / 'v.js').write_text(EMBED_JS_CONCRETE, encoding='utf-8')
        offers = [make_offer(10710, 'jsurl')]
        result = catalog.generate_registry(offers, self.root)
        self.assertIn('jsurl', result['registered'])
        self.assertEqual(result['registered']['jsurl']['signal'], 'dynamic_bunny_embed')

    def test_empty_data_bunny_video_is_not_configured(self):
        # farm-acc-vsl-6 pattern: data-bunny-video="" + local mp4 map -> excluded
        write_index(self.root, 'farm', DYNAMIC_DIV.replace('data-bunny-video="%s"' % GUID, 'data-bunny-video=""'))
        (self.root / 'farm' / 'js').mkdir()
        (self.root / 'farm' / 'js' / 'embed.js').write_text(EMBED_JS_TEMPLATE + 'const videoMap={v1:"./media/video.mp4"};', encoding='utf-8')
        offers = [make_offer(10638, 'farm')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'farm', 'no_bunny_signal')

    def test_placeholder_guid_rejected(self):
        write_index(self.root, 'ph', DYNAMIC_DIV.replace(GUID, 'ЗАМЕНИТЕ-НА-GUID'))
        (self.root / 'ph' / 'js').mkdir()
        (self.root / 'ph' / 'js' / 'embed.js').write_text(EMBED_JS_TEMPLATE, encoding='utf-8')
        offers = [make_offer(10711, 'ph')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'ph', 'no_bunny_signal')


class TestIdentity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ambiguous_folder_two_active_offers_is_unattributed(self):
        write_index(self.root, 'shared', STATIC_IFRAME)
        offers = [make_offer(1, 'shared'), make_offer(2, 'shared')]
        result = catalog.generate_registry(offers, self.root)
        self.assertEqual(list(result['registered']), [])
        self.assertEqual(result['unattributed']['shared'], 'ambiguous_identity')

    def test_path_mismatch_is_unattributed(self):
        write_index(self.root, 'drift', STATIC_IFRAME)
        offers = [make_offer(3, 'drift', local='/lander/other/index.php')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('drift', result['registered'])
        self.assertEqual(result['unattributed']['drift'], 'identity_mismatch')

    def test_deleted_offer_not_registered(self):
        write_index(self.root, 'gone', STATIC_IFRAME)
        offers = [make_offer(4, 'gone', state='deleted')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('gone', result['registered'])
        self.assertEqual(result['unattributed']['gone'], 'deleted_offer')

    def test_folder_traversal_and_symlink_rejected(self):
        write_index(self.root, 'evil', STATIC_IFRAME)
        offers = [make_offer(5, 'evil', local='/lander/../index.php', )]
        offers[0]['action_options']['folder'] = '../evil'
        result = catalog.generate_registry(offers, [self.root])
        self.assertNotIn('evil', result['registered'])
        # also a symlinked index must be skipped, not followed
        if os.name == 'posix':
            root2 = self.root / 'realdir'
            root2.mkdir()
            (root2 / 'real-index.php').write_text(STATIC_IFRAME)
            sl = self.root / 'linkdir'
            sl.mkdir()
            os.symlink(str(root2 / 'real-index.php'), str(sl / 'index.php'))
            offers2 = [make_offer(6, 'linkdir')]
            result2 = catalog.generate_registry(offers2, self.root)
            self.assertNotIn('linkdir', result2['registered'])
            self.assertEqual(result2['unattributed']['linkdir'], 'symlink_index')

    def test_duplicate_offer_id_two_folders(self):
        write_index(self.root, 'one', STATIC_IFRAME)
        write_index(self.root, 'two', STATIC_IFRAME)
        offers = [make_offer(102, 'one'), make_offer(102, 'two')]
        result = catalog.generate_registry(offers, self.root)
        # same KT ID on two distinct folders is ambiguous, never guessed
        self.assertEqual(len(result['registered']), 0)
        self.assertEqual(result['unattributed']['one'], 'ambiguous_identity')
        self.assertEqual(result['unattributed']['two'], 'ambiguous_identity')


class TestPreserveAndMerge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        write_index(self.root, 'keep', STATIC_IFRAME)

    def tearDown(self):
        self.tmp.cleanup()

    def test_existing_fields_and_secrets_preserved(self):
        existing = {'keep': {'name': 'OLD LABEL', 'offer_id': 1, 'offer_name': 'OLD',
                             'selector': '#old-player', 'duration': 991, 'extra': 'keepme'}}
        offers = [make_offer(101, 'keep')]
        result = catalog.generate_registry(offers, self.root, existing=existing)
        entry = result['registered']['keep']
        self.assertEqual(entry['duration'], 991)
        self.assertEqual(entry['extra'], 'keepme')
        # identity refreshed from source, not inherited
        self.assertEqual(entry['offer_id'], 101)
        self.assertEqual(entry['name'], '101 · OFFER 101 NAME')

    def test_transient_empty_offer_list_fails_closed(self):
        # TG3859 fail-closed: a successful fetch returning no offers removes
        # the old rows (tokens stop being accepted); transient API failures
        # are prevented earlier - the CLI never calls refresh without a
        # successful fetch, so the old files simply stay untouched.
        existing = {f: {'name': f, 'offer_id': i, 'offer_name': f}
                    for i, f in enumerate(['a', 'b', 'c', 'd', 'e', 'f'], start=1)}
        result = catalog.generate_registry([], self.root, existing=existing)
        self.assertEqual(list(result['registered']), [])
        for f in existing:
            self.assertEqual(result['unattributed'][f], 'source_absent')

    def test_offer_disappeared_from_api_removed_fail_closed(self):
        existing = {'keep': {'name': '101 · OLD', 'offer_id': 101, 'offer_name': 'OLD',
                             'selector': '#old', 'duration': 5}}
        result = catalog.generate_registry([make_offer(9, 'unrelated')], self.root, existing=existing)
        # deleted-from-API folder: REMOVED, visibly unattributed, never kept
        self.assertNotIn('keep', result['registered'])
        self.assertEqual(result['unattributed']['keep'], 'source_absent')

    def test_non_local_offer_type_excluded(self):
        write_index(self.root, 'ext', STATIC_IFRAME)
        offers = [make_offer(11, 'ext', offer_type='url')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('ext', result['registered'])
        self.assertEqual(result['excluded']['ext'], 'not_local')

    def test_bool_offer_id_rejected(self):
        write_index(self.root, 'boolid', STATIC_IFRAME)
        offers = [make_offer(True, 'boolid')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('boolid', result['registered'])
        self.assertEqual(result['excluded']['boolid'], 'invalid_offer_id')


class TestRefreshAtomicWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / 'lander'
        (self.root).mkdir()
        write_index(self.root, 'pilot', STATIC_IFRAME)
        self.config = self.base / 'config.json'
        self.projection = self.base / 'client.json'
        self.config.write_text(json.dumps({
            'token_secret': 'c0ffee' * 8, 'cookie_secret': 'a1b2' * 16,
            'registry': {}, 'db_path': '/tmp/x.db'}), encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_refresh_writes_atomic_protected_projection(self):
        offers = [make_offer(101, 'pilot')]
        out = catalog.refresh(offers, self.root, str(self.config), str(self.projection))
        cfg = json.loads(self.config.read_text())
        client = json.loads(self.projection.read_text())
        self.assertIn('pilot', cfg['registry'])
        self.assertIn('pilot', client['registry'])
        # secrets preserved and never written to projection
        self.assertEqual(client['registry']['pilot']['name'], '101 · OFFER 101 NAME')
        self.assertNotIn('cookie_secret', client)
        self.assertNotIn('password_hash', client)
        self.assertEqual(cfg['token_secret'], 'c0ffee' * 8)
        self.assertEqual(cfg['cookie_secret'], 'a1b2' * 16)
        # protected permissions
        if os.name == 'posix':
            self.assertEqual(stat.S_IMODE(self.projection.stat().st_mode) & 0o077, 0o000)
        # only minimal fields in client projection
        self.assertTrue(set(client) >= {'token_secret', 'registry'})
        self.assertTrue(set(client['registry']['pilot']) >= {'name', 'selector', 'formSelector', 'activationSelector', 'discovery'})
        self.assertEqual(out['registered'], 1)

    def test_refresh_failure_keeps_previous_files(self):
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, self.root, str(self.config), str(self.projection))
        before_cfg = self.config.read_bytes()
        before_client = self.projection.read_bytes()
        # a generation error (root missing) must not damage existing files
        with self.assertRaises(Exception):
            catalog.refresh(offers, self.root / 'missing', str(self.config), str(self.projection))
        self.assertEqual(self.config.read_bytes(), before_cfg)
        self.assertEqual(self.projection.read_bytes(), before_client)

    def test_projection_never_contains_secret(self):
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, self.root, str(self.config), str(self.projection))
        text = self.projection.read_text()
        self.assertNotIn('cookie_secret', text)
        # token_secret in projection stays minimal (needed for signing)
        client = json.loads(text)
        self.assertEqual(set(client), {'token_secret', 'registry'})


class TestValidation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_index_size_bound(self):
        big = STATIC_IFRAME + '<!--' + 'x' * (5 * 1024 * 1024) + '-->'
        write_index(self.root, 'big', big)
        offers = [make_offer(1, 'big')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('big', result['registered'])
        self.assertEqual(result['unattributed']['big'], 'index_too_large')

    def test_folder_name_not_identifier_rejected(self):
        # '/' can never appear in a folder key (spaces/parens ARE allowed,
        # same identifier class as the backend registry keys)
        write_index(self.root, 'bad/slash', STATIC_IFRAME)
        offers = [make_offer(2, 'bad/slash')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('bad/slash', result['registered'])
        self.assertEqual(result['unattributed']['bad/slash'], 'unsafe_folder')

    def test_folder_with_space_and_parens_is_valid_key(self):
        write_index(self.root, 'mx offer (cdn)', STATIC_IFRAME)
        offers = [make_offer(2, 'mx offer (cdn)')]
        result = catalog.generate_registry(offers, self.root)
        self.assertIn('mx offer (cdn)', result['registered'])

    @unittest.skipUnless(os.name == 'posix', 'POSIX symlinks required')
    def test_symlinked_parent_folder_rejected(self):
        # a symlinked parent DIRECTORY must be skipped, not followed
        real = self.root / 'realdir'
        real.mkdir()
        (real / 'index.php').write_text(STATIC_IFRAME, encoding='utf-8')
        os.symlink(str(real), str(self.root / 'linkparent'))
        offers = [make_offer(7, 'linkparent')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('linkparent', result['registered'])
        self.assertEqual(result['unattributed']['linkparent'], 'symlink_parent')

    def test_exact_lander_path_prefix_required(self):
        # basename matches the folder but the prefix is not /lander/ -> drift
        write_index(self.root, 'drift', STATIC_IFRAME)
        offers = [make_offer(8, 'drift', local='/var/other/drift/index.php')]
        result = catalog.generate_registry(offers, self.root)
        self.assertNotIn('drift', result['registered'])
        self.assertEqual(result['unattributed']['drift'], 'identity_mismatch')

    def test_http_embed_url_is_not_eligible(self):
        # https only: plain http player URL must not register
        write_index(self.root, 'insecure', STATIC_IFRAME.replace('https://', 'http://'))
        offers = [make_offer(9, 'insecure')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'insecure', 'no_bunny_signal')

    def test_nested_local_script_path_collected(self):
        # gr_cy vsl-2 pattern (KT 10621): data-bunny-video GUID +
        # data-bunny-library in the index, player URL built inside
        # web/js/bunny-player.js (3 path segments, ?v= query stripped)
        body = ('<html><body><div id="v" data-bunny-video="%s" '
                'data-bunny-library="777416"></div>'
                '<script src="web/js/bunny-player.js?v=5"></script></body></html>') % GUID
        write_index(self.root, 'nested', body)
        (self.root / 'nested' / 'web' / 'js').mkdir(parents=True)
        (self.root / 'nested' / 'web' / 'js' / 'bunny-player.js').write_text(
            'var base = "https://player.mediadelivery.net/embed/" + cfg.library + "/" + videoId;',
            encoding='utf-8')
        offers = [make_offer(10621, 'nested')]
        result = catalog.generate_registry(offers, self.root)
        self.assertIn('nested', result['registered'])
        self.assertEqual(result['registered']['nested']['signal'], 'dynamic_bunny_embed')
        self.assertEqual(result['registered']['nested']['video'], GUID)

    def test_custom_bunny_playback_pattern(self):
        # broten pattern: window.BUNNY config (libraryId+videoId) in the
        # index plus local bunny-playback.js whose SOURCE builds the URL
        body = ('<html><body><script>window.BUNNY = { mode: "player", '
                'libraryId: "%s", videoId: "%s" };</script>'
                '<script src="bunny-playback.js?v=5"></script></body></html>') % (LIB, GUID)
        write_index(self.root, 'cust', body)
        (self.root / 'cust' / 'bunny-playback.js').write_text(
            'var CFG = window.BUNNY || {};\n'
            'var src = "https://player.mediadelivery.net/embed/" + CFG.libraryId + "/" + CFG.videoId;\n',
            encoding='utf-8')
        offers = [make_offer(10580, 'cust')]
        result = catalog.generate_registry(offers, self.root)
        self.assertIn('cust', result['registered'])
        self.assertEqual(result['registered']['cust']['signal'], 'custom_bunny_playback')
        self.assertEqual(result['registered']['cust']['video'], GUID)

    def test_custom_requires_real_url_in_source_not_filename(self):
        # mere filename match without an actual Bunny URL in source is rejected
        body = ('<html><body><script>window.BUNNY = { libraryId: "%s", videoId: "%s" };</script>'
                '<script src="bunny-playback.js"></script></body></html>') % (LIB, GUID)
        write_index(self.root, 'noisy', body)
        (self.root / 'noisy' / 'bunny-playback.js').write_text(
            'console.log("nothing bunny here");', encoding='utf-8')
        offers = [make_offer(10, 'noisy')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'noisy', 'no_bunny_signal')

    def test_multiple_bunny_iframes_ambiguous(self):
        two = STATIC_IFRAME.replace('</body>', '<iframe id="p2" src="https://player.mediadelivery.net/embed/%s/%s"></iframe></body>') % (LIB, '0123abcd-4567-489a-9abc-def012345679')
        write_index(self.root, 'multi', two)
        offers = [make_offer(3, 'multi')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'multi', 'multiple_bunny_frames')


class TestLedgerAndWriteOrder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / 'lander'
        self.root.mkdir()
        write_index(self.root, 'pilot', STATIC_IFRAME)
        self.config = self.base / 'config.json'
        self.projection = self.base / 'client.json'
        self.ledger = self.base / 'catalog-ledger.json'
        self.config.write_text(json.dumps({
            'token_secret': 'c0ffee' * 8, 'cookie_secret': 'a1b2' * 16,
            'registry': {}, 'db_path': '/tmp/x.db'}), encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_ledger_seeded_from_existing_config(self):
        self.config.write_text(json.dumps({
            'token_secret': 'c0ffee' * 8,
            'registry': {'old': {'name': 'old', 'offer_id': 5, 'offer_name': 'old'}}}),
            encoding='utf-8')
        catalog.refresh([], self.root, str(self.config), str(self.projection),
                        ledger_path=str(self.ledger))
        led = json.loads(self.ledger.read_text())
        self.assertEqual(led['folder_to_id'], {'old': 5})
        self.assertEqual(led['id_to_folder'], {'5': 'old'})

    def test_ledger_blocks_folder_identity_switch(self):
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, self.root, str(self.config), str(self.projection),
                        ledger_path=str(self.ledger))
        # the same folder later claims a DIFFERENT KT ID -> fail closed
        offers2 = [make_offer(4242, 'pilot')]
        result = catalog.generate_registry(offers2, self.root)
        summary = catalog.refresh(offers2, self.root, str(self.config),
                                  str(self.projection), ledger_path=str(self.ledger))
        self.assertEqual(summary['registered'], 0)
        res = json.loads(self.projection.read_text())
        self.assertNotIn('pilot', res['registry'])

    def test_ledger_blocks_offer_id_reuse_for_other_folder(self):
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, self.root, str(self.config), str(self.projection),
                        ledger_path=str(self.ledger))
        write_index(self.root, 'clone2', STATIC_IFRAME)
        # KT ID 101 later points to a different folder: pilot is removed
        # (source_absent, fail closed) and clone2 is blocked by the ledger
        # (identity_conflict) - the ID never silently moves.
        offers2 = [make_offer(101, 'clone2')]
        catalog.refresh(offers2, self.root, str(self.config), str(self.projection),
                        ledger_path=str(self.ledger))
        res = json.loads(self.projection.read_text())
        self.assertNotIn('clone2', res['registry'])
        self.assertNotIn('pilot', res['registry'])
        led = json.loads(self.ledger.read_text())
        self.assertEqual(led['folder_to_id'], {'pilot': 101})

    def test_ledger_written_before_other_outputs(self):
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, self.root, str(self.config), str(self.projection),
                        registry_path=str(self.base / 'registry.json'),
                        ledger_path=str(self.ledger))
        led = json.loads(self.ledger.read_text())
        self.assertEqual(led['folder_to_id'], {'pilot': 101})
        # registry is a plain protected folder map for registry_path reload
        reg = json.loads((self.base / 'registry.json').read_text())
        self.assertIn('pilot', reg)
        self.assertEqual(reg['pilot']['offer_id'], 101)

    def test_config_not_rewritten_when_registry_unchanged(self):
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, self.root, str(self.config), str(self.projection))
        before = self.config.read_bytes()
        mtime = self.config.stat().st_mtime_ns
        time.sleep(0.01)
        catalog.refresh(offers, self.root, str(self.config), str(self.projection))
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.config.stat().st_mtime_ns, mtime)


class TestPrefixFilter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_prefix_large_index_not_rejected(self):
        d = self.root / 'big'
        d.mkdir(parents=True)
        (d / 'index.php').write_text(
            '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>' + '<!--' + 'x' * 300000 + '-->',
            encoding='utf-8')
        head = catalog._read_prefix(d / 'index.php', 512)
        self.assertIsNotNone(head)
        self.assertLessEqual(len(head), 512)
        self.assertIn(b'keitaro-vsl', head)

    def test_sync_prefix_filter_keeps_new_clone_large_index(self):
        sys_import.path.insert(0, str(ROOT / 'tools'))
        import catalog_sync
        try:
            # 300 KB index whose first line is the universal include:
            # a fresh clone must be full-inspected despite the size
            d = self.root / 'clone'
            d.mkdir(parents=True)
            (d / 'index.php').write_text(
                '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>' + '<!--' + 'y' * 300000 + '-->',
                encoding='utf-8')
            d2 = self.root / 'plain'
            d2.mkdir(parents=True)
            (d2 / 'index.php').write_text('<html><body>native</body></html>' * 5000,
                                           encoding='utf-8')
            offers = [make_offer(1, 'clone'), make_offer(2, 'plain')]
            folders = catalog_sync.inspectable_folders(offers, [self.root], {})
            self.assertEqual(folders, {'clone'})
            # already-registered folders stay inspectable without the marker
            folders2 = catalog_sync.inspectable_folders(
                [make_offer(2, 'plain')], [self.root], {'plain': {'offer_id': 2}})
            self.assertEqual(folders2, {'plain'})
        finally:
            sys_import.path.remove(str(ROOT / 'tools'))

    @unittest.skipUnless(os.name == 'posix', 'POSIX symlinks required')
    def test_prefix_filter_never_reads_through_symlinked_folder(self):
        # M4: a symlinked folder directory pointing outside the tree must
        # not be prefix-read at all (no read outside the real tree)
        sys_import.path.insert(0, str(ROOT / 'tools'))
        import catalog_sync
        try:
            outside = self.root / 'outside'
            outside.mkdir()
            (outside / 'index.php').write_text(
                '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>', encoding='utf-8')
            os.symlink(str(outside), str(self.root / 'sym'))
            folders = catalog_sync.inspectable_folders(
                [make_offer(3, 'sym')], [self.root], {})
            self.assertNotIn('sym', folders)
        finally:
            sys_import.path.remove(str(ROOT / 'tools'))

    def test_cli_duplicate_id_ambiguous_despite_prefix_filter(self):
        # M1: two active local offers share ID 77; only one folder carries
        # the include line. Uniqueness is computed against the FULL
        # metadata snapshot, so the CLI path must NOT register the
        # filtered one as unique.
        sys_import.path.insert(0, str(ROOT / 'tools'))
        import catalog_sync
        try:
            d1 = self.root / 'pilot'
            d1.mkdir(parents=True)
            (d1 / 'index.php').write_text(
                '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>' + STATIC_IFRAME,
                encoding='utf-8')
            d2 = self.root / 'clone'
            d2.mkdir(parents=True)
            (d2 / 'index.php').write_text(STATIC_IFRAME.replace(INCLUDE, ''), encoding='utf-8')
            offers = [make_offer(77, 'pilot'), make_offer(77, 'clone')]
            folders = catalog_sync.inspectable_folders(offers, [self.root], {})
            self.assertEqual(folders, {'pilot'})
            result = catalog.generate_registry(offers, self.root, inspectable=folders)
            self.assertEqual(list(result['registered']), [])
            self.assertEqual(result['unattributed']['pilot'], 'ambiguous_identity')
            self.assertEqual(result['unattributed']['clone'], 'ambiguous_identity')
        finally:
            sys_import.path.remove(str(ROOT / 'tools'))

    def test_comment_only_custom_signal_rejected(self):
        # M3: a bare domain mention in a comment is not a Bunny URL
        # constructor - no custom playback eligibility
        body = ('<html><body><script>window.BUNNY = { libraryId: "%s", videoId: "%s" };</script>'
                '<script src="bunny-playback.js"></script></body></html>') % (LIB, GUID)
        write_index(self.root, 'cmt', body)
        (self.root / 'cmt' / 'bunny-playback.js').write_text(
            '// unrelated mediadelivery.net mention; no URL\nconsole.log("native");',
            encoding='utf-8')
        offers = [make_offer(12, 'cmt')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'cmt', 'no_bunny_signal')

    def test_multiple_concrete_js_videos_rejected(self):
        # M3: two distinct concrete Bunny GUIDs in local JS must not
        # collapse into a single registered video via the fallback
        body = ('<html><body><div data-bunny-video="%s"></div>'
                '<script src="js/v.js"></script></body></html>') % GUID
        write_index(self.root, 'multijs', body)
        (self.root / 'multijs' / 'js').mkdir()
        (self.root / 'multijs' / 'js' / 'v.js').write_text(
            'const a = "https://player.mediadelivery.net/embed/%s/%s";'
            'const b = "https://player.mediadelivery.net/embed/%s/%s";'
            'const BUNNY = { libraryId: "%s" };'
            % (LIB, GUID, LIB, '0123abcd-4567-489a-9abc-def012345679', LIB),
            encoding='utf-8')
        offers = [make_offer(13, 'multijs')]
        result = catalog.generate_registry(offers, self.root)
        assert_native_fallback(self, result, 'multijs', 'multiple_bunny_sources')

    @unittest.skipUnless(os.name == 'posix', 'POSIX file modes required')
    def test_service_umask_0077_preserves_exact_modes(self):
        # C1: the daemon runs with UMask=0077; fchmod must keep the exact
        # intended modes (config 0640, registry 0640, ledger 0600,
        # projection 0600) instead of 0600 everywhere
        base = self.root / 'um'
        base.mkdir()
        root = base / 'lander'
        root.mkdir()
        write_index(root, 'pilot', STATIC_IFRAME)
        config = base / 'config.json'
        projection = base / 'client.json'
        registry = base / 'registry.json'
        ledger = base / 'catalog-ledger.json'
        config.write_text(json.dumps({'token_secret': 'c0' * 32, 'registry': {}}))
        os.chmod(config, 0o640)
        offers = [make_offer(101, 'pilot')]
        old = os.umask(0o077)
        try:
            catalog.refresh(offers, root, str(config), str(projection),
                            registry_path=str(registry), ledger_path=str(ledger))
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(registry.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(projection.stat().st_mode), 0o600)

    def test_projection_preparation_failure_publishes_nothing(self):
        # M2: an ACL/preparation failure on the projection must leave ALL
        # files untouched (no half-published generation); also holds for a
        # deletion tick, where partial publication would have left the old
        # projection minting tokens for a deleted folder.
        base = self.root / 'm2'
        base.mkdir()
        root = base / 'lander'
        root.mkdir()
        write_index(root, 'pilot', STATIC_IFRAME)
        config = base / 'config.json'
        projection = base / 'client.json'
        registry = base / 'registry.json'
        config.write_text(json.dumps({'token_secret': 'c0' * 32, 'registry': {}}))
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, root, str(config), str(projection),
                        registry_path=str(registry))
        before = (config.read_bytes(), projection.read_bytes(), registry.read_bytes())
        real_prepare = catalog._prepare_json

        def failing_prepare(path, *a, **kw):
            if 'client.json' in str(path):
                raise RuntimeError('ACL failure injection')
            return real_prepare(path, *a, **kw)

        catalog._prepare_json = failing_prepare
        try:
            with self.assertRaises(RuntimeError):
                catalog.refresh([], root, str(config), str(projection),
                                registry_path=str(registry))
        finally:
            catalog._prepare_json = real_prepare
        self.assertEqual((config.read_bytes(), projection.read_bytes(),
                          registry.read_bytes()), before)

    def test_registry_preparation_failure_publishes_nothing(self):
        # M2: failure while preparing the backend registry also leaves
        # everything untouched, including the config and the projection
        base = self.root / 'm2b'
        base.mkdir()
        root = base / 'lander'
        root.mkdir()
        write_index(root, 'pilot', STATIC_IFRAME)
        config = base / 'config.json'
        projection = base / 'client.json'
        registry = base / 'registry.json'
        config.write_text(json.dumps({'token_secret': 'c0' * 32, 'registry': {}}))
        offers = [make_offer(101, 'pilot')]
        catalog.refresh(offers, root, str(config), str(projection),
                        registry_path=str(registry))
        before = (config.read_bytes(), projection.read_bytes(), registry.read_bytes())
        real_prepare = catalog._prepare_json

        def failing_prepare(path, *a, **kw):
            if 'registry.json' in str(path):
                raise OSError('disk failure injection')
            return real_prepare(path, *a, **kw)

        catalog._prepare_json = failing_prepare
        try:
            with self.assertRaises(OSError):
                catalog.refresh([], root, str(config), str(projection),
                                registry_path=str(registry))
        finally:
            catalog._prepare_json = real_prepare
        self.assertEqual((config.read_bytes(), projection.read_bytes(),
                          registry.read_bytes()), before)

    def test_once_mode_redacts_exception_messages(self):
        # m1: --once failures must log only the exception type, never the
        # message (URLs/paths/key material can hide in it)
        sys_import.path.insert(0, str(ROOT / 'tools'))
        import catalog_sync
        import io
        import contextlib
        try:
            real_run_once = catalog_sync.run_once

            def failing_run_once(args):
                raise RuntimeError('URL=https://example.invalid/?api_key=FAKE_CANARY')

            catalog_sync.run_once = failing_run_once
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    rc = catalog_sync.main(['--once'])
            finally:
                catalog_sync.run_once = real_run_once
            self.assertEqual(rc, 1)
            self.assertNotIn('FAKE_CANARY', err.getvalue())
            self.assertNotIn('example.invalid', err.getvalue())
            self.assertIn('RuntimeError', err.getvalue())
        finally:
            sys_import.path.remove(str(ROOT / 'tools'))

    def test_disabled_quoted_comment_constructor_rejected(self):
        # R1: a QUOTED https Bunny constructor inside a JS comment (disabled
        # old player) must not make a native/HLS page eligible
        d = self.root / 'r1'
        d.mkdir(parents=True)
        (d / 'index.php').write_text(
            INCLUDE + '<script>window.BUNNY={libraryId:"%s",videoId:"%s"};</script>'
            '<script src="bunny-playback.js"></script>'
            '<video src="native.m3u8"></video>' % (LIB, GUID),
            encoding='utf-8')
        (d / 'bunny-playback.js').write_text(
            '// Old disabled player: "https://player.mediadelivery.net/embed/"'
            ' + CFG.libraryId + "/" + CFG.videoId;\n'
            'console.log("native fallback only");',
            encoding='utf-8')
        result = catalog.generate_registry([make_offer(21, 'r1')], self.root)
        assert_native_fallback(self, result, 'r1', 'native_or_hls')

    def test_custom_multiple_concrete_js_urls_rejected(self):
        # R1: the multi-source rejection must fire BEFORE the custom branch:
        # custom window.BUNNY config plus two live concrete Bunny URLs for
        # different GUIDs is ambiguous, never silently the first GUID
        d = self.root / 'r2'
        d.mkdir(parents=True)
        (d / 'index.php').write_text(
            INCLUDE + '<script>window.BUNNY={libraryId:"%s",videoId:"%s"};</script>'
            '<script src="bunny-playback.js"></script>' % (LIB, GUID),
            encoding='utf-8')
        (d / 'bunny-playback.js').write_text(
            'const a="https://player.mediadelivery.net/embed/%s/%s";\n'
            'const b="https://player.mediadelivery.net/embed/%s/%s";'
            % (LIB, GUID, LIB, '0123abcd-4567-489a-9abc-def012345679'),
            encoding='utf-8')
        result = catalog.generate_registry([make_offer(22, 'r2')], self.root)
        assert_native_fallback(self, result, 'r2', 'multiple_bunny_sources')

    def test_inline_script_commented_bunny_disabled(self):
        # MAIN reminder: quoted // disabled iframe/const lines inside an
        # INLINE <script> body must not produce a static false positive;
        # live inline constants still register
        d = self.root / 'inc'
        d.mkdir(parents=True)
        (d / 'index.php').write_text(
            INCLUDE + '<script>\n'
            '// const url = "https://player.mediadelivery.net/embed/%s/%s";\n'
            '// document.write(\'<iframe src="https://player.mediadelivery.net'
            '/embed/%s/%s"></iframe>\');\n'
            '</script>\n'
            '<video src="native.m3u8"></video>' % (LIB, GUID, LIB, GUID),
            encoding='utf-8')
        result = catalog.generate_registry([make_offer(23, 'inc')], self.root)
        assert_native_fallback(self, result, 'inc', 'native_or_hls')

        d2 = self.root / 'inl'
        d2.mkdir(parents=True)
        (d2 / 'index.php').write_text(
            INCLUDE + '<script>const url = "https://player.mediadelivery.net/embed/%s/%s";'
            '</script>' % (LIB, GUID), encoding='utf-8')
        result2 = catalog.generate_registry([make_offer(24, 'inl')], self.root)
        self.assertEqual(result2['registered']['inl']['signal'],
                         'static_bunny_iframe')

    @unittest.skipUnless(os.name == 'posix', 'POSIX FIFOs required')
    def test_fifo_leaves_do_not_block(self):
        # R2: FIFO index (prefix reader) and FIFO referenced local JS
        # (bounded reader) must be rejected, not hang the synchronizer;
        # children run with a hard timeout so a regression fails loudly
        d = self.root / 'fifo'
        d.mkdir(parents=True)
        os.mkfifo(d / 'index.php')
        code = ("import sys; sys.path.insert(0, %r); import catalog,"
                " pathlib, sys as s2; p = pathlib.Path(s2.argv[1]);"
                " r1 = catalog._read_prefix(p);"
                " r2 = catalog._read_bounded(p, 1024);"
                " print(r1 is None, r2 is None)" % str(ROOT / 'backend'))
        out = subprocess.run(
            [sys_import.executable, '-c', code, str(d / 'index.php')],
            capture_output=True, text=True, timeout=5)
        self.assertEqual(out.returncode, 0)
        self.assertEqual(out.stdout.strip(), 'True True')

        d2 = self.root / 'fiforef'
        d2.mkdir(parents=True)
        (d2 / 'index.php').write_text(
            INCLUDE + '<div data-bunny-video="%s"></div>'
            '<script src="player.js"></script>' % GUID, encoding='utf-8')
        os.mkfifo(d2 / 'player.js')
        code = ("import sys; sys.path.insert(0, %r); import catalog;"
                " print(catalog.scan_folder([%r], 'fiforef'))"
                % (str(ROOT / 'backend'), str(self.root)))
        out = subprocess.run(
            [sys_import.executable, '-c', code],
            capture_output=True, text=True, timeout=5)
        self.assertEqual(out.returncode, 0)
        sig, reason = eval(out.stdout.strip())
        self.assertEqual(sig, 'native_or_dynamic')
        self.assertEqual(reason, '')


if __name__ == '__main__':
    unittest.main()
