import unittest,tempfile,pathlib,subprocess,os,json,re,html
ROOT=pathlib.Path(__file__).resolve().parents[1]
class NativeBootstrap(unittest.TestCase):
 def test_asset_urls_survive_keitaro_root_relative_url_rewriting(self):
  with tempfile.TemporaryDirectory() as td:
   d=pathlib.Path(td);p=d/'native';p.mkdir();cfg=d/'client.json'
   cfg.write_text(json.dumps({'token_secret':'a'*64,'registry':{'native':{'selector':'auto-bunny','signal':'direct_bunny_hls','discovery':True}}}))
   index=p/'index.php';index.write_text('<?php include '+repr(str(ROOT/'include.php'))+'; ?><html><head></head><body>UNCHANGED</body></html>')
   r=subprocess.run(['php',str(index)],env=dict(os.environ,VSL_CONFIG=str(cfg),HTTP_HOST='traffic.example.test'),capture_output=True,text=True,check=True)
   scripts=re.findall(r'<script[^>]+src="([^"]+)"',r.stdout)
   versions={s.split('?v=')[1] for s in scripts}
   self.assertEqual(len(versions),1);self.assertRegex(versions.pop(),r'\A[0-9a-f]{12}\Z')
   self.assertEqual([s.split('?')[0] for s in scripts],['https://traffic.example.test/_vsl/bunny-bridge.js','https://traffic.example.test/_vsl/client-core.js','https://traffic.example.test/_vsl/client.js'])
 def test_one_include_enables_observed_native_media_without_global_player_hooks(self):
  with tempfile.TemporaryDirectory() as td:
   d=pathlib.Path(td);p=d/'native';p.mkdir();cfg=d/'client.json'
   cfg.write_text(json.dumps({'token_secret':'a'*64,'registry':{'native':{'selector':'auto-bunny','signal':'direct_bunny_hls','discovery':True}}}))
   index=p/'index.php';index.write_text('<?php include '+repr(str(ROOT/'include.php'))+'; ?><html><head></head><body>UNCHANGED</body></html>')
   r=subprocess.run(['php',str(index)],env=dict(os.environ,VSL_CONFIG=str(cfg)),capture_output=True,text=True,check=True)
   self.assertEqual(r.stderr,'');m=re.search(r'data-vsl="([^"]+)"',r.stdout);self.assertIsNotNone(m)
   conf=json.loads(html.unescape(m[1]));self.assertIs(conf.get('nativeMedia'),True)
   self.assertNotIn('VSLHlsProvenance',r.stdout);self.assertIn('/_vsl/bunny-bridge.js',r.stdout)
   self.assertTrue(r.stdout.endswith('UNCHANGED</body></html>'))
