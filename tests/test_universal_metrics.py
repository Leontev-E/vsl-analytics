import unittest,tempfile,pathlib,sys,time,json
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from server import App,Reject
class Metrics(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.app=App({'registry':{'a':{'name':'10 · A','offer_id':10,'offer_name':'A','duration':100}},'db_path':self.tmp.name+'/events.db','token_secret':'aa'*32,'cookie_secret':'bb'*32})
 def tearDown(self):self.app.close();self.tmp.cleanup()
 def add(self,sid,ev):
  t=self.app.sign_token({'offer':'a','sid':str(sid)*32,'exp':int(time.time())+100,'test':True})
  self.app.ingest({'token':t,'events':[dict(seq=i+1,**e) for i,e in enumerate(ev)]})
 def row(self):return self.app.summary(test=True)['offers'][0]
 def test_denominators_are_page_sessions_not_orphan_events(self):
  self.add(1,[{'type':'page'},{'type':'play'},{'type':'form_visible'},{'type':'form_submit'}]);self.add(2,[{'type':'page'}]);self.add(3,[{'type':'play'},{'type':'form_submit'}])
  r=self.row();self.assertEqual(r['sessions'],2);self.assertEqual(r['plays'],1);self.assertEqual(r['video_open_pct'],50);self.assertEqual(r['form_visible_pct'],50);self.assertEqual(r['form_submit_pct'],50)
 def test_depth_union_not_seek_and_exit_last_observed_not_max(self):
  self.add(1,[{'type':'page'},{'type':'play'},{'type':'duration','t':100},{'type':'time','t':10,'delta':10},{'type':'seek','t':90},{'type':'time','t':95,'delta':5},{'type':'seek','t':2},{'type':'time','t':7,'delta':5},{'type':'leave','t':7}])
  r=self.row();self.assertEqual(r['watched_depth_pct'],15);self.assertEqual(r['exit_sessions'],1);self.assertEqual(next(x['sessions'] for x in r['exits'] if x['start']<=7<x['end']),1);self.assertEqual(r['duration_known_sessions'],1)
 def test_unknown_duration_is_unavailable_until_observed(self):
  self.app.registry['a']['duration']=0;self.add(1,[{'type':'page'},{'type':'play'},{'type':'time','t':10,'delta':10}]);self.assertIsNone(self.row()['watched_depth_pct'])
  self.add(2,[{'type':'page'},{'type':'play'},{'type':'duration','t':50},{'type':'time','t':10,'delta':10}]);r=self.row();self.assertEqual(r['watched_depth_pct'],20);self.assertEqual(r['duration_known_sessions'],1)
 def test_duration_strict_bounded_numeric_only(self):
  self.app.validate_event({'seq':1,'type':'duration','t':60})
  for t in (0,-1,True,86401,'60'):
   with self.assertRaises(Reject):self.app.validate_event({'seq':1,'type':'duration','t':t})
 def test_registry_reload_atomic_and_preserves_on_bad_file(self):
  f=pathlib.Path(self.tmp.name)/'registry.json';self.app.cfg['registry_path']=str(f);f.write_text(json.dumps({'a':self.app.registry['a'],'b':{'offer_id':11,'offer_name':'clone','name':'11 · clone','duration':0}}));self.app.summary();self.assertIn('b',self.app.registry)
  f.write_text('{');self.app.summary();self.assertIn('b',self.app.registry)

 def test_unplayed_player_duration_does_not_change_depth(self):
  self.add(1,[{'type':'page'},{'type':'play','player':0},{'type':'duration','player':0,'t':100},{'type':'time','player':0,'t':10,'delta':10},{'type':'duration','player':1,'t':1}]);self.assertEqual(self.row()['watched_depth_pct'],10)
 def test_multiplayer_depth_duration_order_and_orphan_immutability(self):
  self.add(1,[{'type':'page'},{'type':'play','player':0},{'type':'duration','player':0,'t':100},{'type':'duration','player':0,'t':90},{'type':'time','player':0,'t':10,'delta':10},{'type':'play','player':1},{'type':'duration','player':1,'t':50},{'type':'time','player':1,'t':5,'delta':5}]);before=self.row();self.assertEqual(before['watched_depth_pct'],10)
  self.add(2,[{'type':'duration','t':86400},{'type':'time','t':999,'delta':1}]);self.assertEqual(before,self.row())
 def test_rebind_rejected_across_restart(self):
  self.add(1,[{'type':'page'}]);f=pathlib.Path(self.tmp.name)/'registry.json';self.app.cfg['registry_path']=str(f);f.write_text(json.dumps({'a':{'name':'20 · B','offer_id':20,'offer_name':'B'}}));self.app.refresh_registry();self.assertNotIn('a',self.app.registry)
  with self.assertRaises(Reject):self.add(2,[{'type':'page'}])
  self.app.close();self.app=App(dict(self.app.cfg,registry={'a':{'name':'20 · B','offer_id':20,'offer_name':'B'}}));self.assertNotIn('a',self.app.registry)
 def test_failed_binding_publication_never_admits_unpersisted_identity(self):
  from unittest.mock import patch
  import os
  f=pathlib.Path(self.tmp.name)/'registry.json';self.app.cfg['registry_path']=str(f)
  b={'name':'20 · B','offer_id':20,'offer_name':'B','duration':0}
  f.write_text(json.dumps({'a':self.app.registry['a'],'b':b}));replace=os.replace
  def fail_binding(src,dst):
   if pathlib.Path(dst)==self.app.identity_path:raise OSError('injected binding storage failure')
   return replace(src,dst)
  with patch('server.os.replace',side_effect=fail_binding):
   for _ in range(2):
    self.app.refresh_registry();self.assertNotIn('b',self.app.registry);self.assertNotIn('b',self.app.identities)
  self.assertNotIn('b',json.loads(self.app.identity_path.read_text()))
  self.app.refresh_registry();self.assertEqual(self.app.identities['b'],20)
  token=self.app.sign_token({'offer':'b','sid':'b'*32,'exp':int(time.time())+100,'test':True})
  self.app.ingest({'token':token,'events':[{'seq':1,'type':'page'}]})
  replacement={'b':dict(b,offer_id=30,name='30 · C',offer_name='C')};f.write_text(json.dumps(replacement))
  self.app.close();self.app=App(dict(self.app.cfg,registry=replacement))
  self.assertNotIn('b',self.app.registry)
  with self.assertRaises(Reject):self.app.verify_token(token)
  self.assertFalse(any(r['offer_id']==30 for r in self.app.summary(test=True)['offers']))
