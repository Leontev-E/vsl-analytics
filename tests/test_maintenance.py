import unittest,tempfile,sys,pathlib,time,threading,concurrent.futures,sqlite3
try:
 import resource
except ImportError:
 resource=None
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'backend'))
from server import App
class MaintenanceTests(unittest.TestCase):
 def cfg(self,t):return {'token_secret':'a1'*32,'cookie_secret':'b2'*32,'db_path':t+'/db','registry':{'pilot':{'name':'Pilot','duration':100}},'maintenance_seconds':.1}
 def legacy(self,cfg,events):
  with sqlite3.connect(cfg['db_path']) as c:
   c.execute('CREATE TABLE events (offer TEXT NOT NULL,sid TEXT NOT NULL,test INTEGER NOT NULL,seq INTEGER NOT NULL,type TEXT NOT NULL,player INTEGER,form INTEGER,t REAL,delta REAL,muted INTEGER,visible INTEGER,conscious INTEGER,created INTEGER NOT NULL,PRIMARY KEY(offer,sid,seq))')
   c.executemany('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',events)
 def test_retention_excludes_expired_legacy_without_destroying_backup_source(self):
  with tempfile.TemporaryDirectory() as t:
   cfg=self.cfg(t);now=int(time.time())
   self.legacy(cfg,(('pilot',format(i,'032x'),0,1,'page',0,0,None,None,None,None,None,now-31*86400) for i in range(20001)))
   a=App(cfg)
   try:
    a.cleanup(force=True);self.assertEqual(a.summary()['totals']['sessions'],0)
    with a.db() as c:
     self.assertEqual(c.execute('SELECT count(*) FROM vsl_active').fetchone()[0],0)
     self.assertEqual(c.execute('SELECT count(*) FROM vsl_daily').fetchone()[0],0)
     self.assertEqual(c.execute('SELECT count(*) FROM events').fetchone()[0],20001)
   finally:a.close()
   self.assertFalse(a.maintenance.is_alive())
 def test_300k_legacy_migration_and_concurrent_summaries_below_memory_budget(self):
  with tempfile.TemporaryDirectory() as t:
   cfg=self.cfg(t);now=int(time.time())
   self.legacy(cfg,(('pilot',format(i//1000,'032x'),0,i%1000+1,'time' if i%1000 else 'page',0,0,float(i%1000),1.0 if i%1000 else None,1,1,0,now) for i in range(301000)))
   a=App(cfg)
   try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:r=list(pool.map(lambda _:a.summary(),range(3)))
    self.assertTrue(all(d['totals']['sessions']==301 for d in r))
    if resource is not None:self.assertLess(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,180000)
    with a.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM events').fetchone()[0],301000)
   finally:a.close()
if __name__=='__main__':unittest.main()
