import unittest,pathlib,sys,json,os,subprocess,tempfile,threading,urllib.request,urllib.error
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'))
from server import App,make_server
class Bootstrap(unittest.TestCase):
 def test_isolated_bridge_is_deferred_without_modifying_player_globals(self):
  with tempfile.TemporaryDirectory() as td:
   d=pathlib.Path(td);(d/'fixture').mkdir();config=d/'client.json';config.write_text(json.dumps({'token_secret':'aa'*32,'registry':{'fixture':{'selector':'auto-bunny','discovery':True}}}))
   index=d/'fixture/index.php';index.write_text('<?php @include '+repr(str(ROOT/'include.php'))+'; ?><html><head lang="en"><script>window.LANDING=1;</script></head><body>KEEP</body></html>')
   r=subprocess.run(['php',str(index)],env=dict(os.environ,VSL_CONFIG=str(config),VSL_ORIGIN='https://vsl.example.com'),capture_output=True,text=True,check=True)
   self.assertEqual(r.stderr,'');self.assertIn('KEEP',r.stdout)
   self.assertNotIn('VSLHlsProvenance',r.stdout)
   self.assertRegex(r.stdout,r'<script defer src="https://vsl\.example\.com/_vsl/bunny-bridge\.js\?v=[0-9a-f]{12}"></script>')
   self.assertLess(r.stdout.index('/_vsl/bunny-bridge.js'),r.stdout.index('/_vsl/client.js'))
   self.assertNotIn('<script src=',r.stdout,'no synchronously fetched analytics asset')
 def test_isolated_bridge_asset_served_same_origin_without_auth(self):
  with tempfile.TemporaryDirectory() as td:
   app=App({'token_secret':'aa'*32,'cookie_secret':'bb'*32,'registry':{},'db_path':str(pathlib.Path(td)/'events.db')});server=make_server(app,port=0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
   try:
    try:r=urllib.request.urlopen('http://127.0.0.1:'+str(server.server_address[1])+'/_vsl/bunny-bridge.js')
    except urllib.error.HTTPError as exc:r=exc
    self.assertEqual(r.status,200);self.assertIn(b'VSLBunnyBridge',r.read());self.assertIn('javascript',r.headers['Content-Type'])
   finally:server.shutdown();server.server_close();thread.join();app.close()
if __name__=='__main__':unittest.main()
