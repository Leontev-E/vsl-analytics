import unittest,tempfile,pathlib,sys,json,time,secrets,hashlib,base64,hmac,threading,urllib.request,urllib.error,http.cookiejar,sqlite3,re
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'))
try:import server as mod
except ImportError:mod=None
class BackendTests(unittest.TestCase):
 def setUp(self):
  self.assertIsNotNone(mod,'backend implementation missing')
  self.tmp=tempfile.TemporaryDirectory();self.d=pathlib.Path(self.tmp.name);self.salt='12'*16;self.password='test-password-strong'
  self.cfg={'token_secret':'ab'*32,'cookie_secret':'cd'*32,'password_salt':self.salt,'password_hash':hashlib.scrypt(self.password.encode(),salt=bytes.fromhex(self.salt),n=16384,r=8,p=1,dklen=32).hex(),'registry':{'pilot':{'name':'Pilot','code':'1','duration':100}},'db_path':str(self.d/'events.db'),'secure_cookie':False}
  self.app=mod.App(self.cfg);self.http=mod.make_server(self.app,port=0);self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start();self.base='http://127.0.0.1:'+str(self.http.server_address[1]);self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
 def tearDown(self):
  if hasattr(self,'http'):self.http.shutdown();self.http.server_close();self.thread.join()
  if hasattr(self,'tmp'):self.tmp.cleanup()
 def token(self,test=False,exp=None):return self.app.sign_token({'offer':'pilot','sid':'1'*32,'exp':exp or int(time.time())+7200,'test':test})
 def req(self,path,body=None,headers=None,opener=None):
  h={'Origin':self.base};h.update(headers or {})
  if body is not None:
   if isinstance(body,dict):body=json.dumps(body).encode();h.setdefault('Content-Type','application/json')
   else:body=body.encode()
  r=urllib.request.Request(self.base+'/_vsl'+path,data=body,headers=h)
  try:
   with (opener or self.opener).open(r,timeout=3) as x:return x.status,x.read(),dict(x.headers)
  except urllib.error.HTTPError as e:return e.code,e.read(),dict(e.headers)
 def events(self,events,**kw):return self.req('/events',{'token':kw.pop('token',self.token()),'events':events},**kw)
 def login(self):
  import re,urllib.parse
  code,body,h=self.req('/login');self.assertEqual(code,200);csrf=re.search(rb'name="csrf-token" content="([^"]+)"',body)[1].decode()
  return self.req('/login',urllib.parse.urlencode({'password':self.password,'csrf':csrf}),headers={'Content-Type':'application/x-www-form-urlencoded'})
 def test_unauthorized_data_and_no_public_dashboard(self):
  self.assertEqual(self.req('/api/summary')[0],401);self.assertEqual(self.req('/health')[0],200);self.assertNotIn(b'pilot',self.req('/health')[1]);self.assertNotIn(b'VSL',self.req('/api/summary')[1])
 def test_login_csrf_password_and_cookie(self):
  self.assertEqual(self.req('/login','password=bad&csrf=bad',headers={'Content-Type':'application/x-www-form-urlencoded'})[0],403)
  self.login();code,body,h=self.req('/api/summary');self.assertEqual(code,200);self.assertIn('offers',json.loads(body));self.assertIn('no-store',h['Cache-Control'])
 def test_wrong_origin_denied(self):self.assertEqual(self.events([{'seq':1,'type':'page'}],headers={'Origin':'https://evil.test'})[0],403)
 def test_token_tamper_expiry_and_unknown_offer(self):
  for tok in [self.token()+'x',self.token(exp=int(time.time())-1),self.app.sign_token({'offer':'other','sid':'a'*32,'exp':int(time.time())+60,'test':False})]:self.assertEqual(self.events([{'seq':1,'type':'page'}],token=tok)[0],403)
 def test_unknown_and_personal_fields_rejected(self):
  for event in [{'seq':1,'type':'page','phone':'secret'},{'seq':1,'type':'server_accepted'},{'seq':True,'type':'page'},{'seq':1,'type':'time','t':5,'delta':999},{'seq':1,'type':'time','t':float('nan'),'delta':1}]:self.assertEqual(self.events([event])[0],400,event)
 def test_dedup_union_seek_gap_and_test_segregation(self):
  ev=[{'seq':1,'type':'page'},{'seq':2,'type':'play','conscious':False},{'seq':3,'type':'time','t':5,'delta':5,'muted':True,'visible':True},{'seq':4,'type':'seek','t':80},{'seq':5,'type':'time','t':85,'delta':5,'muted':False,'visible':True},{'seq':6,'type':'time','t':5,'delta':5,'muted':True,'visible':True},{'seq':7,'type':'form_submit','form':0}]
  self.assertEqual(self.events(ev)[0],200);self.assertEqual(self.events(ev)[0],200)
  t=self.app.sign_token({'offer':'pilot','sid':'2'*32,'exp':int(time.time())+100,'test':True});self.assertEqual(self.events([{'seq':1,'type':'page'}],token=t)[0],200)
  self.login();d=json.loads(self.req('/api/summary')[1]);self.assertEqual(d['totals']['sessions'],1);self.assertEqual(d['totals']['watch_seconds'],10);self.assertEqual(d['offers'][0]['form_submit'],1);self.assertEqual(d['totals']['conscious'],0)
  d=json.loads(self.req('/api/summary?test=1')[1]);self.assertEqual(d['totals']['sessions'],1)
 def test_body_batch_and_session_caps(self):
  self.assertEqual(self.events([{'seq':i+1,'type':'page'} for i in range(51)])[0],400)
  self.assertEqual(self.req('/events','x'*33000)[0],413)
  self.app.max_session_events=2;self.assertEqual(self.events([{'seq':1,'type':'page'},{'seq':2,'type':'play'}])[0],200);self.assertEqual(self.events([{'seq':3,'type':'play'}])[0],429)
 def test_diagnostic_token_requires_csrf_and_test_true(self):
  self.login();self.assertEqual(self.req('/api/diagnostic-token',{'offer':'pilot'})[0],403)
  csrf=self.app.csrf_for(self.app.last_session_for_test()) if hasattr(self.app,'last_session_for_test') else None
  # Obtain csrf from real protected dashboard.
  import re
  body=self.req('/dashboard')[1];m=re.search(rb'name="csrf-token" content="([^"]+)"',body);self.assertIsNotNone(m)
  code,body,h=self.req('/api/diagnostic-token',{'offer':'pilot'},headers={'X-CSRF-Token':m[1].decode()});self.assertEqual(code,200);payload=self.app.verify_token(json.loads(body)['token']);self.assertTrue(payload['test'])
 def test_empty_sync_and_logout_preserve_auth_csrf(self):
  from unittest.mock import patch
  import re
  self.login();csrf=re.search(rb'name="csrf-token" content="([^"]+)"',self.req('/dashboard')[1])[1].decode()
  self.assertEqual(self.req('/api/sync','')[0],403)
  with patch('server.broker_request',return_value={'status':'pending'}):
   self.assertEqual(self.req('/api/sync','',headers={'X-CSRF-Token':csrf})[0],202)
  self.assertEqual(self.req('/logout','',headers={'X-CSRF-Token':csrf})[0],200)
  self.assertEqual(self.req('/api/offers')[0],401)
 def test_brand_assets_are_same_origin_with_exact_mime_and_binary_format(self):
  font='/app/assets/'+next((ROOT/'web/app/assets').glob('onest-*.woff2')).name
  for path,mime,magic in [('/favicon.svg','image/svg+xml',b'<svg'),('/favicon.ico','image/x-icon',b'\x00\x00\x01\x00'),('/apple-touch-icon.png','image/png',b'\x89PNG'),(font,'font/woff2',b'wOF2')]:
   code,body,headers=self.req(path)
   self.assertEqual(code,200,path);self.assertEqual(headers['Content-Type'],mime);self.assertTrue(body.startswith(magic))
  self.assertEqual(self.req('/vendor/ONEST-OFL.txt')[0],404)
 def test_panel_pages_carry_csrf_and_a_fresh_style_nonce(self):
  seen=set()
  for _ in range(2):
   code,body,h=self.req('/login');self.assertEqual(code,200)
   nonce=re.search(rb'name="csp-nonce" content="([A-Za-z0-9_-]{16,})"',body)[1].decode();seen.add(nonce)
   self.assertIn("style-src 'self' 'nonce-"+nonce+"'",h['Content-Security-Policy']);self.assertIn("script-src 'self';",h['Content-Security-Policy'])
   self.assertEqual(h['Cache-Control'],'no-store, no-transform');self.assertNotIn(b'{{',body);self.assertNotRegex(body,rb'<script(?![^>]*\bsrc=)[^>]*>');self.assertNotRegex(body,rb'\sstyle=')
  self.assertEqual(len(seen),2,'nonce must change per response')
  self.login();code,body,h=self.req('/dashboard');self.assertEqual(code,200);self.assertRegex(body,rb'name="csrf-token" content="[0-9a-f]{64}"');self.assertIn("'nonce-",h['Content-Security-Policy'])
  self.assertNotIn("'nonce-",self.req('/api/offers')[2]['Content-Security-Policy'])
 def test_login_errors_are_distinct_and_signed_in_login_goes_to_dashboard(self):
  import urllib.parse
  form={'Content-Type':'application/x-www-form-urlencoded'}
  code,body,h=self.req('/login','password=x&csrf=bad.1.sig',headers=form);self.assertEqual((code,json.loads(body)['error']),(403,'login expired'))
  csrf=re.search(rb'name="csrf-token" content="([^"]+)"',self.req('/login')[1])[1].decode()
  code,body,h=self.req('/login',urllib.parse.urlencode({'password':'wrong','csrf':csrf}),headers=form);self.assertEqual((code,json.loads(body)['error']),(403,'invalid password'))
  self.login()
  class NoRedirect(urllib.request.HTTPRedirectHandler):
   def redirect_request(self,*a,**k):return None
  jar=[x for x in self.opener.handlers if isinstance(x,urllib.request.HTTPCookieProcessor)][0]
  code,body,h=self.req('/login',opener=urllib.request.build_opener(jar,NoRedirect()));self.assertEqual((code,h.get('Location')),(302,'/_vsl/dashboard'))
 def test_app_assets_are_hashed_build_files_only(self):
  files=sorted(p.name for p in (ROOT/'web/app/assets').iterdir())
  js=next(f for f in files if f.startswith('dashboard-') and f.endswith('.js'));css=next(f for f in files if f.endswith('.css'))
  code,body,h=self.req('/app/assets/'+js);self.assertEqual((code,h['Content-Type']),(200,'application/javascript'));self.assertIn('immutable',h['Cache-Control'])
  self.assertEqual(self.req('/app/assets/'+css)[2]['Content-Type'],'text/css')
  for bad in ['/app/assets/../../backend/server.py','/app/assets/%2e%2e%2fserver.py','/app/assets/missing-0000.js','/app/assets/x.html','/app/login.html','/app/dashboard.html','/app/assets/']:
   self.assertEqual(self.req(bad)[0],404,bad)
  html=(ROOT/'web/app/dashboard.html').read_text(encoding='utf-8')
  for ref in re.findall(r'/_vsl/app/assets/([^"]+)',html):self.assertIn(ref,files)
 def test_old_dashboard_files_are_gone(self):
  for path in ['/dashboard.js','/dashboard.css','/onest.woff2','/login.html']:self.assertEqual(self.req(path)[0],404,path)
 def test_retention_and_storage_contains_no_personal_fields(self):
  self.events([{'seq':1,'type':'page'}]);con=sqlite3.connect(self.cfg['db_path']);cols=[x[1] for x in con.execute('pragma table_info(events)')];self.assertFalse(set(cols)&{'ip','phone','name','url','ua','referrer'});con.execute('update events set created=?',(int(time.time())-31*86400,));con.commit();con.close();self.app.cleanup(force=True);con=sqlite3.connect(self.cfg['db_path']);self.assertEqual(con.execute('select count(*) from events').fetchone()[0],0);con.close()
 def test_concurrent_duplicate_requests_are_idempotent(self):
  from concurrent.futures import ThreadPoolExecutor
  def send(_):return self.events([{'seq':1,'type':'page'}],opener=urllib.request.build_opener())[0]
  with ThreadPoolExecutor(max_workers=6) as pool:self.assertEqual(set(pool.map(send,range(12))),{200})
  self.login();self.assertEqual(json.loads(self.req('/api/summary')[1])['totals']['sessions'],1)
if __name__=='__main__':unittest.main()
