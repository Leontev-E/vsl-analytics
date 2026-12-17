import unittest, tempfile, json, os, subprocess, pathlib, re, html, base64, hmac, hashlib, time
ROOT=pathlib.Path(__file__).resolve().parents[1]
class IncludeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.d=pathlib.Path(self.tmp.name); (self.d/'pilot').mkdir();(self.d/'clone').mkdir()
  self.config={'token_secret':'a'*64,'registry':{'pilot':{'code':'101','name':'Pilot','selector':'#bunny-player','activationSelector':'#soundBtn','formSelector':'form'}}}
  self.path=self.d/'config.json';self.path.write_text(json.dumps(self.config))
 def tearDown(self):self.tmp.cleanup()
 def render(self,folder='pilot',config=True):
  p=self.d/folder/'index.php';p.write_text('<?php @include '+repr(str(ROOT/'include.php'))+'; ?><html><head></head><body>ORIGINAL</body></html>')
  env=dict(os.environ,VSL_CONFIG=str(self.path) if config else str(self.d/'missing'))
  return subprocess.run(['php',str(p)],env=env,capture_output=True,text=True)
 def test_registered_include_emits_signed_random_page_token(self):
  p=self.render();self.assertEqual(p.returncode,0);self.assertTrue(p.stdout.endswith('ORIGINAL</body></html>'));self.assertEqual(p.stderr,'')
  m=re.search(r'data-vsl="([^"]+)"',p.stdout);self.assertIsNotNone(m,'include must emit configuration for registered folder')
  cfg=json.loads(html.unescape(m[1]));token=cfg['token'];payload,sig=token.split('.')
  self.assertTrue(hmac.compare_digest(sig,hmac.new(bytes.fromhex('a'*64),payload.encode(),hashlib.sha256).hexdigest()))
  d=json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)));self.assertEqual(d['offer'],'pilot');self.assertFalse(d['test']);self.assertRegex(d['sid'],r'^[a-f0-9]{32}$');self.assertLess(abs(d['exp']-(time.time()+7200)),5)
  self.assertEqual(cfg['selector'],'#bunny-player');self.assertNotIn('a'*64,p.stdout)
  self.assertNotEqual(token,json.loads(html.unescape(re.search(r'data-vsl="([^"]+)"',self.render().stdout)[1]))['token'])
 def test_unregistered_clone_emits_first_page_pending_bootstrap(self):
  text=self.render('clone').stdout
  cfg=json.loads(html.unescape(re.search(r'data-vsl="([^"]+)"',text)[1]))
  self.assertEqual(cfg['selector'],'auto-bunny');self.assertTrue(cfg['discovery']);self.assertTrue(cfg['nativeMedia'])
  payload=cfg['token'].split('.')[0];self.assertEqual(json.loads(base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)))['offer'],'clone')
  self.assertTrue(text.endswith('ORIGINAL</body></html>'))
 def test_missing_config_fails_open_silently(self):
  p=self.render(config=False);self.assertEqual((p.stdout,p.stderr,p.returncode),('<html><head></head><body>ORIGINAL</body></html>','',0))
 def test_corrupt_config_fails_open(self):
  self.path.write_text('{bad');p=self.render();self.assertEqual((p.stdout,p.stderr),('<html><head></head><body>ORIGINAL</body></html>',''))
 def test_redirect_preserves_headers_and_no_output(self):
  p=self.d/'pilot'/'index.php';p.write_text('<?php @include '+repr(str(ROOT/'include.php'))+'; header("Location: https://example.invalid"); return; ?>')
  r=subprocess.run(['php',str(p)],env=dict(os.environ,VSL_CONFIG=str(self.path)),capture_output=True,text=True);self.assertEqual((r.stdout,r.stderr),('',''))
 def test_config_html_escaped(self):
  self.config['registry']['pilot']['selector']='</script><img src=x onerror=alert(1)>';self.path.write_text(json.dumps(self.config));p=self.render();self.assertNotIn('<img',p.stdout);self.assertNotIn('</script><img',p.stdout)
if __name__=='__main__':unittest.main()
