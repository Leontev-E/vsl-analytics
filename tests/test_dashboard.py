"""V4 panel (app/, React + HeroUI): the built pages the server fills and serves."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / 'web' / 'app'


class PanelBuildTests(unittest.TestCase):
    def test_pages_have_placeholders_and_no_inline_code(self):
        for name in ('login.html', 'dashboard.html'):
            html = (APP / name).read_text(encoding='utf-8')
            self.assertIn('name="csrf-token" content="{{CSRF}}"', html)
            self.assertIn('name="csp-nonce" content="{{NONCE}}"', html)
            self.assertIn('class="light" data-theme="light"', html)
            self.assertNotRegex(html, r'<script(?![^>]*\bsrc=)[^>]*>', 'inline script breaks script-src self')
            self.assertNotRegex(html, r'\sstyle=')
            self.assertNotIn('http', re.sub(r'<link rel="(icon|alternate icon|apple-touch-icon)"[^>]*>', '', html))
            for ref in re.findall(r'/_vsl/app/assets/([^"]+)', html):
                self.assertTrue((APP / 'assets' / ref).is_file(), ref)

    def test_bundle_is_light_same_origin_and_free_of_inlined_assets(self):
        css = ''.join(p.read_text(encoding='utf-8') for p in (APP / 'assets').glob('*.css'))
        self.assertNotIn('url(data:', css.replace(' ', ''), 'data: URIs are blocked by the panel CSP')
        self.assertIn('@media', css)
        js = ''.join(p.read_text(encoding='utf-8') for p in (APP / 'assets').glob('*.js'))
        self.assertIn('/api/offers', js)
        self.assertIn('/api/stats', js)
        self.assertNotIn('2 шаблона', js)

    @unittest.skipUnless((ROOT / 'app' / 'src').is_dir(), 'release archives ship the build, not app/ sources')
    def test_sources_and_build_stay_in_step(self):
        src = (ROOT / 'app' / 'src' / 'dashboard' / 'Catalog.tsx').read_text(encoding='utf-8')
        js = ''.join(p.read_text(encoding='utf-8') for p in (APP / 'assets').glob('dashboard-*.js'))
        for text in ('Проверить новые офферы', 'Только с трафиком'):
            self.assertIn(text, src)
            self.assertIn(text, js, 'rebuild app/ (npm run build) after changing sources')


if __name__ == '__main__':
    unittest.main()
