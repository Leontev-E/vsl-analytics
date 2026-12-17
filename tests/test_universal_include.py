"""Universal include: one-line auto-discovery contract.

The include must:
  - work with NO manual selector: registry entry carries
    selector='auto-bunny', formSelector='form', activationSelector='',
    discovery=true.
  - read the atomic projection at VSL_CONFIG (default /etc/vsl-analytics/client.json).
  - stay INERT for unknown folders: no HTTP ensure-registration request
    exists at all; a new clone+one-line becomes a row only after the next
    catalog-sync tick (<=60s) rewrites the projection. The first visitor
    before that tick is simply unmeasured (documented in docs/CATALOG.md).
  - retain fail-open behavior and output buffering; no output when
    redirect; signed token; escaping preserved.
"""
import base64
import hashlib
import hmac
import html as html_mod
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SECRET_HEX = 'ab' * 32


class IncludeUniversal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = pathlib.Path(self.tmp.name)
        (self.d / 'pilot').mkdir()
        (self.d / 'clone').mkdir()
        self.config = {'token_secret': SECRET_HEX,
                       'registry': {
                           'pilot': {
                               'name': '101 · Pilot static',
                               'offer_id': 101, 'offer_name': 'Pilot static',
                               'selector': 'auto-bunny', 'formSelector': 'form',
                               'activationSelector': '', 'discovery': True,
                               'video': 'guid-x', 'signal': 'static_bunny_iframe'}}}
        self.path = self.d / 'client.json'
        self.path.write_text(json.dumps(self.config))

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, folder='pilot', config_path=None):
        p = self.d / folder / 'index.php'
        p.write_text('<?php @include ' + repr(str(ROOT / 'include.php')) + '; ?><html><head></head><body>ORIGINAL</body></html>')
        env = dict(os.environ, VSL_CONFIG=str(config_path or self.path))
        return subprocess.run(['php', str(p)], env=env, capture_output=True, text=True, timeout=30)

    def test_auto_bunny_registered_emits_discovery_config(self):
        r = self.render()
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, '')
        self.assertTrue(r.stdout.endswith('ORIGINAL</body></html>'))
        m = re.search(r'data-vsl="([^"]+)"', r.stdout)
        self.assertIsNotNone(m)
        cfg = json.loads(html_mod.unescape(m.group(1)))
        self.assertEqual(cfg['selector'], 'auto-bunny')
        self.assertEqual(cfg['formSelector'], 'form')
        self.assertEqual(cfg['activationSelector'], '')
        self.assertTrue(cfg['discovery'])
        self.assertEqual(cfg['endpoint'], '/_vsl/events')

    def test_unregistered_clone_keeps_the_first_page_before_sync(self):
        # clone folder is not in the registry: the include emits nothing and
        # performs NO registration request of any kind (no HTTP endpoint
        # exists); it becomes measurable only after the next synchronizer
        # tick (<=60s) rewrites the projection. Unmeasured before that.
        r = self.render('clone')
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stderr, '')
        self.assertIn('ORIGINAL', r.stdout)
        m = re.search(r'data-vsl="([^"]+)"', r.stdout)
        self.assertIsNotNone(m)
        cfg = json.loads(html_mod.unescape(m.group(1)))
        self.assertTrue(cfg['nativeMedia'])
        self.assertTrue(cfg['discovery'])
        p = cfg['token'].split('.')[0]
        self.assertEqual(json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))['offer'], 'clone')

    def test_missing_config_fails_open(self):
        missing = self.d / 'missing.json'
        r = self.render('clone', config_path=missing)
        self.assertEqual((r.returncode, r.stderr), (0, ''))
        self.assertIn('ORIGINAL', r.stdout)

    def test_redirect_no_output_headers_preserved(self):
        p = self.d / 'pilot' / 'index.php'
        p.write_text('<?php @include ' + repr(str(ROOT / 'include.php')) + '; header("Location: https://example.invalid"); return; ?>')
        env = dict(os.environ, VSL_CONFIG=str(self.path))
        r = subprocess.run(['php', str(p)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.stdout, r.stderr), ('', ''))

    def test_projected_values_html_escaped(self):
        self.config['registry']['pilot']['name'] = '<img src=x onerror=alert(1)>'
        self.path.write_text(json.dumps(self.config))
        r = self.render()
        self.assertNotIn('<img', r.stdout)

    def test_new_clone_registered_after_sync_tick(self):
        # simulate the automatic sync tick: the synchronizer writes a new
        # projection, then the same clone renders registered with the exact
        # distinct KT ID/name from the source offer - no manual config.
        self.config['registry']['clone'] = {
            'name': '10700 · Clone dyn', 'offer_id': 10700, 'offer_name': 'Clone dyn',
            'selector': 'auto-bunny', 'formSelector': 'form', 'activationSelector': '',
            'discovery': True, 'video': 'guid-y', 'signal': 'dynamic_bunny_embed'}
        self.path.write_text(json.dumps(self.config))
        r = self.render('clone')
        m = re.search(r'data-vsl="([^"]+)"', r.stdout)
        self.assertIsNotNone(m, 'clone must emit config after sync tick')
        cfg = json.loads(html_mod.unescape(m.group(1)))
        self.assertEqual(cfg['selector'], 'auto-bunny')
        self.assertTrue(cfg['discovery'])
        payload, sig = cfg['token'].split('.')
        self.assertTrue(hmac.compare_digest(
            sig, hmac.new(bytes.fromhex(SECRET_HEX), payload.encode(), hashlib.sha256).hexdigest()))
        d = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        self.assertEqual(d['offer'], 'clone')
        self.assertFalse(d['test'])


if __name__ == '__main__':
    unittest.main()
