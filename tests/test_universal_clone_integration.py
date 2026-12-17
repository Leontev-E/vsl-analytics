"""One-line clone -> autonomous CLI tick -> PHP signed token -> compact API metrics.
Synthetic local offer metadata/files only. No Keitaro writes, leads or external HTTP.
"""
import html,json,pathlib,re,subprocess,sys,tempfile,time,unittest,os
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'));from server import App,Reject
GUID='0123abcd-4567-489a-9abc-def012345678'
class CloneIntegration(unittest.TestCase):
 def test_clone_single_include_tick_exact_identity_token_metrics_and_table(self):
  with tempfile.TemporaryDirectory() as temp:
   root=pathlib.Path(temp);lander=root/'lander';lander.mkdir();cfgpath=root/'config.json';client=root/'client.json';registry=root/'registry.json';ledger=root/'ledger.json'
   cfg=dict(registry={},registry_path=str(registry),token_secret='aa'*32,cookie_secret='bb'*32,db_path=str(root/'events.db'))
   cfgpath.write_text(json.dumps(cfg));client.write_text(json.dumps({k:cfg[k] for k in ('registry','token_secret')}))
   offers=[];names={901:'Synthetic Bunny original',902:'Synthetic Bunny clone'}
   for oid,folder in ((901,'original'),(902,'clone')):
    p=lander/folder;p.mkdir()
    # Identical cloned content, only first-line include and independent API folder ID.
    body='<html><head><title>fixture</title></head><body><iframe src="https://player.mediadelivery.net/embed/777416/'+GUID+'"></iframe><form></form></body></html>'
    include='<?php @include "/opt/keitaro-vsl/current/include.php"; ?>\n'
    (p/'index.php').write_text(include+body+' '*1024)
    offers.append(dict(id=oid,name=names[oid],state='active',offer_type='local',local_path='/lander/'+folder+'/index.php',action_options={'folder':folder}))
   api=root/'offers.json';api.write_text(json.dumps(offers))
   command=[sys.executable,str(ROOT/'tools/catalog_sync.py'),'--once','--offers-file',str(api),'--root',str(lander),'--config',str(cfgpath),'--projection',str(client),'--registry',str(registry),'--ledger',str(ledger)]
   subprocess.run(command,check=True,capture_output=True,timeout=15)
   registered=json.loads(registry.read_text());self.assertEqual({e['offer_id'] for e in registered.values()},{901,902});self.assertTrue(all(e['selector']=='auto-bunny' for e in registered.values()))
   app=App(json.loads(cfgpath.read_text()))
   try:
    for folder in ('original','clone'):
     # Render the canonical fixture through this checkout after catalog validation.
     # No writes to a real /opt installation and no production include execution.
     index=lander/folder/'index.php';source=index.read_text();index.write_text(source.replace('/opt/keitaro-vsl/current/include.php',str(ROOT/'include.php').replace('\\','/')))
     env=dict(os.environ,VSL_CONFIG=str(client));result=subprocess.run(['php',str(lander/folder/'index.php')],check=True,capture_output=True,text=True,env=env,timeout=10)
     index.write_text(source)
     tags=re.findall('data-vsl="([^"]+)"',result.stdout);self.assertEqual(len(tags),1);bootstrap=json.loads(html.unescape(tags[0]));self.assertIs(bootstrap['discovery'],True)
     oid=registered[folder]['offer_id'];payload=app.verify_token(bootstrap['token']);self.assertEqual(payload['offer'],folder)
     events=[dict(seq=1,type='page'),dict(seq=2,type='play',player=0),dict(seq=3,type='duration',player=0,t=100),dict(seq=4,type='time',player=0,t=10,delta=10)]
     ack=app.ingest(dict(token=bootstrap['token'],events=events));self.assertEqual(ack['offer_id'],oid);self.assertEqual(ack['offer_name'],names[oid]);self.assertEqual(ack['accepted'],4)
    summary=app.summary();self.assertEqual(len(summary['offers']),2)
    catalog_data=app.offers({});self.assertEqual({r['offer_id']:r['offer_name'] for r in catalog_data['items']},names)
    for folder in ('original','clone'):
     stats=app.stats({'offer':[folder]});self.assertEqual(stats['metrics']['opens'],1);self.assertEqual(stats['metrics']['median_depth_pct'],10)
    with app.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM events').fetchone()[0],0)
    # Successful API deletion revokes clone, original remains under its distinct ID.
    api.write_text(json.dumps(offers[:1]));subprocess.run(command,check=True,capture_output=True,timeout=15);app.refresh_registry();self.assertNotIn('clone',app.registry)
    with self.assertRaises(Reject):app.verify_token(bootstrap['token'])
   finally:app.close()
