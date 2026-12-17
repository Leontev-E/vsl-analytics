import unittest,tempfile,pathlib,sys,secrets,time
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from server import App
class Identity(unittest.TestCase):
 def test_exact_kt_identity_in_summary_and_event_ack(self):
  with tempfile.TemporaryDirectory() as t:
   name='DE GlucoCare Plus - VSL cdn'
   app=App({'registry':{'folder':{'name':'101 · '+name,'offer_id':101,'offer_name':name,'duration':991}},'db_path':t+'/events.db','token_secret':'aa'*32,'cookie_secret':'bb'*32})
   try:
    token=app.sign_token({'offer':'folder','sid':'1'*32,'exp':int(time.time())+60,'test':True})
    ack=app.ingest({'token':token,'events':[{'seq':1,'type':'page'}]})
    self.assertEqual(ack.get('offer_id'),101);self.assertEqual(ack.get('offer_name'),name)
    row=app.summary(test=True)['offers'][0]
    self.assertEqual(row['name'],'101 · '+name);self.assertEqual(row.get('offer_id'),101);self.assertEqual(row.get('offer_name'),name)
   finally:app.close()
 def test_same_video_distinct_offers_stay_separate(self):
  with tempfile.TemporaryDirectory() as t:
   registry={str(i):{'name':str(i)+' · exact '+str(i),'offer_id':i,'offer_name':'exact '+str(i),'video':'same-guid','duration':100} for i in (102,103)}
   app=App({'registry':registry,'db_path':t+'/events.db','token_secret':'aa'*32,'cookie_secret':'bb'*32})
   try:
    for i in registry:
     token=app.sign_token({'offer':i,'sid':'1'*32,'exp':int(time.time())+60,'test':True})
     app.ingest({'token':token,'events':[{'seq':1,'type':'page'}]})
    rows=app.summary(test=True)['offers'];self.assertEqual({r['offer_id'] for r in rows},{102,103});self.assertEqual([r['sessions'] for r in rows],[1,1])
   finally:app.close()
if __name__=='__main__':unittest.main()
