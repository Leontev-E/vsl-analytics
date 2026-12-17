"""Bounded direct Bunny HLS eligibility; synthetic offline fixtures only."""
import os
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
import catalog

GUID = '11111111-2222-3333-4444-555555555555'
OTHER = '0123abcd-4567-489a-9abc-def012345678'
URL = 'https://vz-00000000-abc.b-cdn.net/' + GUID + '/playlist.m3u8'
INCLUDE = '<?php @include "/opt/keitaro-vsl/current/include.php"; ?>'


def offer(oid=10800, folder='hls', name='Exact HLS offer'):
    return {'id': oid, 'name': name, 'state': 'active', 'offer_type': 'local',
            'local_path': '/lander/' + folder + '/index.php',
            'action_options': {'folder': folder}}


class TestBunnyHlsCatalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def resolve(self, body, script=None, offers=None, folder='hls'):
        lander = self.root / folder
        lander.mkdir(exist_ok=True)
        (lander / 'index.php').write_text(INCLUDE + body, encoding='utf-8')
        if script is not None:
            (lander / 'player.js').write_text(script, encoding='utf-8')
        return catalog.generate_registry(offers or [offer(folder=folder)], self.root)

    def assert_registered(self, result, folder='hls', video=GUID):
        self.assertIn(folder, result['registered'], result)
        row = result['registered'][folder]
        self.assertEqual(row['signal'], 'direct_bunny_hls')
        self.assertEqual(row['video'], video)
        self.assertEqual(row['selector'], 'auto-bunny')
        self.assertTrue(row['discovery'])
        return row

    def assert_rejected(self, result):
        self.assertEqual(result['registered'], {})

    def assert_native_fallback(self, result, reason=None):
        row = result['registered']['hls']
        self.assertTrue(row['nativeMedia'])
        self.assertEqual(row['signal'], 'native_or_dynamic')
        self.assertEqual(row['video'], '')
        path = self.root / 'hls' / 'index.php'
        signal, detail = catalog._classify_source(path, path.read_text(encoding='utf-8'))
        self.assertIsNone(signal)
        if reason is not None:
            self.assertEqual(detail, reason)

    def test_actual_bunny_native_video_and_source_attributes(self):
        for body in ('<video src="%s"></video>',
                     '<video data-src="%s"></video>',
                     '<video><source src="%s" type="application/vnd.apple.mpegurl"></video>',
                     '<video><source data-src="%s"></video>'):
            with self.subTest(body=body):
                row = self.assert_registered(self.resolve(body % URL))
                self.assertEqual(row['offer_id'], 10800)
                self.assertEqual(row['offer_name'], 'Exact HLS offer')
                self.assertEqual(row['name'], '10800 · Exact HLS offer')

    def test_other_bunny_host_variant_playlist_and_standard_https_port(self):
        for url in (URL.replace('vz-00000000-abc', 'vz-a1b2c3-99'),
                    URL.replace('/playlist.m3u8', '/720p/video.m3u8'),
                    URL.replace('.net/', '.net:443/') + '?token=fixture&expires=1'):
            with self.subTest(url=url):
                self.assert_registered(self.resolve('<video src="%s"></video>' % url))

    def test_live_inline_and_local_hls_load_source(self):
        script = 'const hls = new Hls(); hls.loadSource("%s");' % URL
        self.assert_registered(self.resolve('<video id="player"></video><script>%s</script>' % script))
        self.assert_registered(self.resolve('<video id="player"></video><script src="player.js"></script>', script))

    def test_only_live_local_script_references_and_imports_qualify(self):
        script = 'hls.loadSource("%s");' % URL
        for body in ('<template><script src="player.js"></script></template>',
                     '<script type="text/plain" src="player.js"></script>',
                     '<script>const sample = \'import "player.js"\';</script>'):
            with self.subTest(body=body):
                self.assert_native_fallback(self.resolve(body, script))
        self.assert_registered(self.resolve('<script type="module">import "./player.js";</script>', script))

    def test_late_player_local_literal_constant_and_native_creation(self):
        script = ('const stream = "%s";'
                  'document.addEventListener("click", () => {'
                  'const video = document.createElement("video");'
                  'const hls = new Hls(); hls.loadSource(stream);'
                  'hls.attachMedia(video); document.body.append(video); });') % URL
        self.assert_registered(self.resolve('<script src="player.js"></script>', script))
        for assignment in ('video.src = "%s";', 'video.setAttribute("src", "%s");',
                           'video.setAttribute("data-src", "%s");'):
            with self.subTest(assignment=assignment):
                script = ('setTimeout(() => {const video = document.createElement("video");'
                          + assignment % URL + 'document.body.append(video);}, 1000);')
                self.assert_registered(self.resolve('<script src="player.js"></script>', script))

    def test_simple_constant_used_by_native_existing_video(self):
        script = ('const stream = "%s"; const player = document.getElementById("player");'
                  'player.src = stream;') % URL
        self.assert_registered(self.resolve('<video id="player"></video><script src="player.js"></script>', script))

    def test_one_include_clone_gets_exact_separate_identity(self):
        body = '<video src="%s"></video>' % URL
        self.resolve(body)
        self.resolve(body, folder='clone')
        offers = [offer(), offer(10801, 'clone', 'Cloned exact title')]
        result = catalog.generate_registry(offers, self.root, inspectable={'hls', 'clone'})
        self.assertEqual(set(result['registered']), {'hls', 'clone'})
        row = self.assert_registered(result, 'clone')
        self.assertEqual(row['offer_id'], 10801)
        self.assertEqual(row['name'], '10801 · Cloned exact title')

    def test_wrong_url_origins_and_nonconcrete_paths_rejected(self):
        bad_urls = [URL.replace('https:', 'http:'), URL.replace('https:', ''),
                    URL.replace('.b-cdn.net', '.b-cdn.net.evil.invalid'),
                    URL.replace('https://', 'https://user:pass@'),
                    URL.replace('.net/', '.net:8443/'),
                    URL.replace('vz-00000000-abc', 'video'),
                    URL.replace(GUID, '${videoId}'),
                    URL.replace('/playlist', '/../playlist'),
                    URL.replace(GUID, 'not-a-guid'),
                    URL.replace('/playlist', '/' + OTHER + '/playlist')]
        for url in bad_urls:
            with self.subTest(url=url):
                self.assert_native_fallback(self.resolve('<video src="%s"></video>' % url))

    def test_unrelated_links_static_mentions_and_inert_markup_rejected(self):
        bodies = ['<a href="%s">download</a>', '<img src="%s">',
                  '<div data-src="%s"></div>', '<source src="%s">',
                  '<script>const documentation = "%s";</script>',
                  '<script>const sample = \'hls.loadSource("%s")\';</script>',
                  '<template><video src="%s"></video></template>',
                  '<textarea><video src="%s"></video></textarea>']
        for body in bodies:
            with self.subTest(body=body):
                self.assert_native_fallback(self.resolve(body % URL))
        self.assert_native_fallback(self.resolve('<script src="%s"></script>' % URL))
        self.assert_native_fallback(self.resolve('<script src="player.js"></script>',
                                          'const documentation = "%s";' % URL))

    def test_disabled_comments_never_register(self):
        for body in ('<!-- <video src="%s"></video> -->',
                     '<script>// hls.loadSource("%s");\n</script>',
                     '<script>/* hls.loadSource("%s"); */</script>'):
            with self.subTest(body=body):
                self.assert_native_fallback(self.resolve(body % URL))
        self.assert_native_fallback(self.resolve('<script src="player.js"></script>',
                                          '// hls.loadSource("%s");' % URL))

    def test_regex_literal_sample_and_reassigned_variable_are_not_sources(self):
        for script in ('const sample = /hls.loadSource("%s")/;' % URL,
                       'let stream = "%s"; stream += ".invalid"; hls.loadSource(stream);' % URL,
                       'let stream = "%s"; stream = "https://example.invalid/v.m3u8"; hls.loadSource(stream);' % URL):
            with self.subTest(script=script):
                self.assert_native_fallback(self.resolve('<script src="player.js"></script>', script))

    def test_multiple_hls_guids_fail_closed_but_same_video_variants_do_not(self):
        body = '<video src="%s"></video><video src="%s"></video>'
        result = self.resolve(body % (URL, URL.replace(GUID, OTHER)))
        self.assert_native_fallback(result, reason='multiple_bunny_sources')
        self.assert_registered(self.resolve(body % (URL, URL.replace('/playlist', '/720p/video'))))

    def test_hls_and_iframe_different_guids_are_ambiguous(self):
        result = self.resolve('<video src="%s"></video><iframe src="https://player.mediadelivery.net/embed/777416/%s"></iframe>' % (URL, OTHER))
        self.assert_native_fallback(result, reason='multiple_bunny_sources')

    def test_local_js_conflicts_with_hls_markup_are_ambiguous(self):
        result = self.resolve('<video src="%s"></video><script src="player.js"></script>' % URL,
                              'hls.loadSource("%s");' % URL.replace(GUID, OTHER))
        self.assert_native_fallback(result, reason='multiple_bunny_sources')

    def test_api_php_is_never_followed_even_with_valid_hls_call(self):
        result = self.resolve('<script src="api.php"></script>')
        (self.root / 'hls' / 'api.php').write_text('hls.loadSource("%s");' % URL)
        self.assert_native_fallback(catalog.generate_registry([offer()], self.root))
        self.assert_native_fallback(result)

    def test_local_js_token_budget_fails_closed_without_losing_native_markup(self):
        script = ';' * 100001 + 'hls.loadSource("%s");' % URL
        self.assert_native_fallback(self.resolve('<script src="player.js"></script>', script))
        self.assert_registered(self.resolve('<video src="%s"></video><script src="player.js"></script>' % URL, script))

    def test_identity_drift_duplicate_identity_and_script_symlink_stay_closed(self):
        body = '<video src="%s"></video>' % URL
        bad = offer()
        bad['local_path'] = '/lander/elsewhere/index.php'
        result = self.resolve(body, offers=[bad])
        self.assert_rejected(result)
        self.assertEqual(result['unattributed']['hls'], 'identity_mismatch')
        result = self.resolve(body, offers=[offer(), offer(10801)])
        self.assert_rejected(result)
        self.assertEqual(result['unattributed']['hls'], 'ambiguous_identity')
        if os.name == 'posix':
            external = self.root / 'external.js'
            external.write_text('hls.loadSource("%s");' % URL)
            (self.root / 'hls' / 'player.js').symlink_to(external)
            self.assert_native_fallback(self.resolve('<script src="player.js"></script>'))


if __name__ == '__main__':
    unittest.main()
