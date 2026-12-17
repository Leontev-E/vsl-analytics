import hashlib
import http.cookiejar
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

import server  # noqa: E402
from trackers import KeitaroAdapter, get_adapter  # noqa: E402


class UniversalFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = pathlib.Path(self.tmp.name)
        self.salt = '34' * 16
        self.password = 'universal-test-pass'
        self.pb_secret = 'pb-secret-999'
        self.cfg = {
            'brand_name': 'VSL Analytics Test',
            'brand_subtitle': 'Universal Mode',
            'tracker_name': 'Binom',
            'timezone': 'UTC',
            'timezone_label': 'UTC',
            'token_secret': '11' * 32,
            'cookie_secret': '22' * 32,
            'password_salt': self.salt,
            'password_hash': hashlib.scrypt(
                self.password.encode(), salt=bytes.fromhex(self.salt), n=16384, r=8, p=1, dklen=32
            ).hex(),
            'postback_secret': self.pb_secret,
            'auto_register': True,
            'auto_registry_path': str(self.d / 'auto-registry.json'),
            'catalog_socket': '',
            'cors_origins': ['https://lp.example.com'],
            'public_token_origins': ['https://lp.example.com'],
            'registry': {
                'de-glucocare': {
                    'name': '101 · DE GlucoCare Plus',
                    'offer_id': 101,
                    'offer_name': 'DE GlucoCare Plus',
                    'duration': 600,
                }
            },
            'db_path': str(self.d / 'events.sqlite3'),
            'secure_cookie': False,
        }
        self.app = server.App(self.cfg)
        self.http = server.make_server(self.app, port=0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.base = 'http://127.0.0.1:' + str(self.http.server_address[1])
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()
        self.app.close()
        self.tmp.cleanup()

    def req(self, path, body=None, headers=None, method=None):
        h = {'Origin': self.base}
        if headers:
            h.update(headers)
        data = None
        if body is not None:
            if isinstance(body, dict):
                data = json.dumps(body).encode()
                h.setdefault('Content-Type', 'application/json')
            else:
                data = body.encode()
        r = urllib.request.Request(self.base + '/_vsl' + path, data=data, headers=h, method=method)
        try:
            with self.opener.open(r, timeout=5) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers)

    def login(self):
        import re
        _, body, _ = self.req('/login')
        csrf = re.search(rb'name="csrf-token" content="([^"]+)"', body)[1].decode()
        code, _, _ = self.req(
            '/login',
            urllib.parse.urlencode({'password': self.password, 'csrf': csrf}),
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assertEqual(code, 200)

    def test_meta_and_embed_js_served(self):
        code, body, _ = self.req('/api/meta')
        self.assertEqual(code, 200)
        meta = json.loads(body)
        self.assertEqual(meta['brand_name'], 'VSL Analytics Test')
        self.assertEqual(meta['tracker_name'], 'Binom')
        self.assertEqual(meta['timezone'], 'UTC')
        self.assertTrue(meta['postbacks_enabled'])

        code2, body2, hdr2 = self.req('/embed.js')
        self.assertEqual(code2, 200)
        self.assertIn('javascript', hdr2['Content-Type'])
        self.assertIn(b'/token?offer=', body2)

    def test_public_token_cors_and_auto_register(self):
        # Disallowed origin rejected
        code_bad, _, _ = self.req('/token?offer=pl-flexovita', headers={'Origin': 'https://evil.example'})
        self.assertEqual(code_bad, 403)

        # Allowed origin gets signed token and CORS header
        code, body, hdr = self.req('/token?offer=pl-flexovita', headers={'Origin': 'https://lp.example.com'})
        self.assertEqual(code, 200)
        self.assertEqual(hdr.get('Access-Control-Allow-Origin'), 'https://lp.example.com')
        tok = json.loads(body)['token']

        # Preflight OPTIONS works for /events
        code_opt, _, hdr_opt = self.req('/events', headers={'Origin': 'https://lp.example.com'}, method='OPTIONS')
        self.assertEqual(code_opt, 204)
        self.assertEqual(hdr_opt.get('Access-Control-Allow-Origin'), 'https://lp.example.com')

        # Auto-registers new offer on first beacon with non-Keitaro UUID click ID
        cid = 'binom-UUID_9981-az'
        code_ev, body_ev, _ = self.req(
            '/events',
            {'token': tok, 'events': [{'seq': 1, 'type': 'page', 'kt': cid}]},
            headers={'Origin': 'https://lp.example.com'},
        )
        self.assertEqual(code_ev, 200)
        self.assertEqual(json.loads(body_ev)['registration'], 'active')
        self.assertIn('pl-flexovita', self.app.registry)
        saved = json.loads((self.d / 'auto-registry.json').read_text(encoding='utf-8'))
        self.assertIn('pl-flexovita', saved)

    def test_s2s_postback_and_standalone_attribution(self):
        # Wrong postback secret denied
        self.assertEqual(self.req('/api/postback?secret=wrong&subid=click1&offer=101&status=lead')[0], 403)

        # Send a VSL watch session linked to click ID 'binom_click_771'
        tok = self.app.sign_token({
            'offer': 'de-glucocare',
            'sid': 'a' * 32,
            'exp': int(time.time()) + 7200,
            'test': False,
        })
        self.assertEqual(self.req('/events', {'token': tok, 'events': [
            {'seq': 1, 'type': 'page', 'kt': 'binom_click_771'},
            {'seq': 2, 'type': 'duration', 'player': 0, 't': 600},
            {'seq': 3, 'type': 'play', 'player': 0, 'conscious': True},
            {'seq': 4, 'type': 'time', 'player': 0, 't': 300, 'delta': 10, 'muted': False, 'visible': True},
            {'seq': 5, 'type': 'form_visible', 'form': 0},
        ]})[0], 200)

        # Lead postback by numeric offer_id (101), then upgrade to sale by POST
        code_l, _, _ = self.req(
            '/api/postback?secret=' + self.pb_secret + '&clickid=binom_click_771&offer=101&status=lead&payout=12.5'
        )
        self.assertEqual(code_l, 200)
        code_s, _, _ = self.req(
            '/api/postback',
            {'secret': self.pb_secret, 'subid': 'binom_click_771', 'offer': 'de-glucocare', 'status': 'sale', 'payout': 24.0, 'cost': 4.5},
        )
        self.assertEqual(code_s, 200)

        self.login()
        # /api/tracker (alias for /api/keitaro) uses S2S postbacks in standalone mode
        c_tr, b_tr, _ = self.req('/api/tracker?offer=de-glucocare')
        self.assertEqual(c_tr, 200)
        tr = json.loads(b_tr)
        self.assertEqual(tr['status'], 'ready')
        self.assertEqual(tr['source'], 'S2S Postback')
        self.assertEqual(tr['conversions'], 1)
        self.assertEqual(tr['sales'], 1)
        self.assertEqual(tr['revenue'], 24.0)
        self.assertEqual(tr['cost'], 4.5)
        self.assertEqual(tr['profit'], 19.5)

        # /api/leads attributes the sale to the 50-75% watch bucket
        c_ld, b_ld, _ = self.req('/api/leads?offer=de-glucocare')
        self.assertEqual(c_ld, 200)
        ld = json.loads(b_ld)
        self.assertEqual(ld['status'], 'ready')
        self.assertEqual(ld['conversions_linked'], 1)
        b50 = next(x for x in ld['buckets'] if x['key'] == '50-75')
        self.assertEqual((b50['sessions'], b50['conversions'], b50['sales']), (1, 1, 1))

        # /api/offers catalog also reflects postback counts
        c_cat, b_cat, _ = self.req('/api/offers')
        self.assertEqual(c_cat, 200)
        cat = json.loads(b_cat)
        self.assertEqual(cat['timezone'], 'UTC')
        self.assertEqual(cat['items'][0]['keitaro']['conversions'], 1)
        self.assertEqual(cat['items'][0]['keitaro']['sales'], 1)

    def test_tracker_adapter_factory(self):
        self.assertIsInstance(get_adapter('keitaro', timezone='UTC'), KeitaroAdapter)
        self.assertIsNone(get_adapter('postback'))
        custom = get_adapter('trackers.custom_example:CustomTrackerExample', timezone='Europe/Berlin')
        self.assertEqual(custom.name, 'CustomTracker')
        self.assertEqual(custom.timezone, 'Europe/Berlin')
        with self.assertRaises(ValueError):
            get_adapter('unknown_tracker_xyz')


if __name__ == '__main__':
    unittest.main()
