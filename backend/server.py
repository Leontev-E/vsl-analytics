#!/usr/bin/env python3
"""Independent privacy-minimal VSL collector. Python 3.9 stdlib, loopback only."""
import contextlib,base64,collections,datetime,hashlib,hmac,http.server,json,math,os,pathlib,re,secrets,sqlite3,threading,time,urllib.parse
from analytics_store import AnalyticsStore, MAX_SEQ, KT_RE, DEPTH_BUCKETS, resolve_tz
from catalog_broker import broker_request
WEB=pathlib.Path(__file__).resolve().parents[1]/'web'
APP_TYPES={'js':'application/javascript','css':'text/css','woff2':'font/woff2','svg':'image/svg+xml','png':'image/png'}
FOLDER_RE=re.compile(r'[A-Za-z0-9_ .()-]{1,255}')
POSTBACK_STATUS={
 'lead':'l','pending':'l','hold':'l','new':'l','reg':'l','registration':'l','l':'l',
 'sale':'s','approved':'s','approve':'s','confirm':'s','confirmed':'s','buy':'s','deposit':'s','s':'s',
 'reject':'r','rejected':'r','decline':'r','declined':'r','trash':'r','cancel':'r','cancelled':'r','r':'r',
}
def csp(style_nonce=None):
 style="'self'"+(" 'nonce-"+style_nonce+"'" if style_nonce else '')
 return "default-src 'self'; script-src 'self'; style-src "+style+"; frame-ancestors 'none'; form-action 'self'"
TYPES={'page','player_ready','play','pause','time','seek','ended','form_dom','form_visible','form_focus','form_submit','cta','duration','leave','heartbeat'}
FIELDS={'seq','type','player','form','t','delta','muted','visible','conscious','kt','preview'}
class Reject(Exception):
 def __init__(self,code,message='rejected'):self.code=code;self.message=message

def b64(b):return base64.urlsafe_b64encode(b).decode().rstrip('=')
def jsonbytes(d):return json.dumps(d,separators=(',',':'),allow_nan=False,ensure_ascii=False).encode()
def union(intervals):
 total=0;end=-1
 for a,b in sorted(intervals):
  if b>end:total+=b-max(a,end);end=b
 return total

class App:
 def __init__(self,cfg):
  self.cfg=cfg;self.registry=cfg['registry'];self.secret=bytes.fromhex(cfg['token_secret']);self.cookie_secret=bytes.fromhex(cfg['cookie_secret'])
  if len(self.secret)!=32 or len(self.cookie_secret)!=32:raise ValueError('invalid secret')
  self.lock=threading.RLock();self.summary_lock=threading.Lock();self.registry_lock=threading.RLock();self.sessions={};self.attempts=collections.deque(maxlen=100);self.last_cleanup=0;self.stop_event=threading.Event()
  self.max_session_events=MAX_SEQ;self.max_day_events=200000;self.max_db_bytes=1024*1024*1024;self.registry_stamp=None
  self.pending={};self.catalog_socket=cfg.get('catalog_socket','/etc/keitaro-vsl/catalog.sock')
  self.tz_name=cfg.get('timezone') or os.environ.get('VSL_TIMEZONE') or 'Europe/Moscow'
  self.tz=resolve_tz(self.tz_name)
  self.tz_label=cfg.get('timezone_label') or os.environ.get('VSL_TIMEZONE_LABEL') or ('МСК' if self.tz_name=='Europe/Moscow' else self.tz_name)
  self.brand_name=cfg.get('brand_name') or os.environ.get('VSL_BRAND_NAME') or 'VSL-аналитика'
  self.brand_subtitle=cfg.get('brand_subtitle') or os.environ.get('VSL_BRAND_SUBTITLE') or 'Воронки и удержание'
  self.postback_secret=cfg.get('postback_secret') or os.environ.get('VSL_POSTBACK_SECRET') or ''
  self.tracker_name=cfg.get('tracker_name') or os.environ.get('VSL_TRACKER_NAME') or ('S2S Postback' if (self.postback_secret and not self.catalog_socket) else 'Трекер')
  self.auto_register=bool(cfg.get('auto_register') or os.environ.get('VSL_AUTO_REGISTER')=='1')
  self.cors_origins=list(cfg.get('cors_origins') or [])
  self.public_token_origins=list(cfg.get('public_token_origins') or [])
  self.db_path=pathlib.Path(cfg['db_path']);self.db_path.parent.mkdir(parents=True,exist_ok=True)
  with self.db() as c:
   c.execute('PRAGMA journal_mode=WAL');c.execute('CREATE TABLE IF NOT EXISTS events (offer TEXT NOT NULL,sid TEXT NOT NULL,test INTEGER NOT NULL,seq INTEGER NOT NULL,type TEXT NOT NULL,player INTEGER,form INTEGER,t REAL,delta REAL,muted INTEGER,visible INTEGER,conscious INTEGER,created INTEGER NOT NULL,PRIMARY KEY(offer,sid,seq))');c.execute('CREATE INDEX IF NOT EXISTS events_created ON events(created)')
  os.chmod(self.db_path,0o600)
  self.identity_path=self.db_path.parent/'identity-bindings.json'
  try:self.identities=json.loads(self.identity_path.read_text())
  except FileNotFoundError:self.identities={}
  self.bind_identities(self.registry)
  if self.auto_register:self._load_auto_registry()
  self.store=AnalyticsStore(str(self.db_path),retention_days=30,max_db_bytes=self.max_db_bytes,tz_name=self.tz_name)
  self.maintenance=threading.Thread(target=self.maintain,daemon=True);self.maintenance.start()
 def _load_auto_registry(self):
  p=self.cfg.get('auto_registry_path')
  if not p:return
  try:
   data=json.loads(pathlib.Path(p).read_text(encoding='utf-8'))
   if isinstance(data,dict):
    for k,e in data.items():
     if k not in self.registry and k not in self.identities and isinstance(e,dict) and FOLDER_RE.fullmatch(k):
      self.registry[k]=e
  except (OSError,ValueError):pass
 def _save_auto_registry(self):
  p=self.cfg.get('auto_registry_path')
  if not p:return
  target=pathlib.Path(p);target.parent.mkdir(parents=True,exist_ok=True)
  tmp=target.with_suffix('.tmp')
  tmp.write_text(json.dumps(self.registry,ensure_ascii=False,indent=2),encoding='utf-8')
  os.replace(tmp,target)
 def meta(self):
  return {'brand_name':self.brand_name,'brand_subtitle':self.brand_subtitle,'tracker_name':self.tracker_name,'timezone':self.tz_name,'timezone_label':self.tz_label,'postbacks_enabled':bool(self.postback_secret),'auto_register':self.auto_register}
 def maintain(self):
  while not self.stop_event.wait(self.cfg.get('maintenance_seconds',60)):
   try:self.cleanup(force=True)
   except sqlite3.Error:pass
 def close(self):
  self.stop_event.set();self.maintenance.join(timeout=10)
  self.store.close()
 @contextlib.contextmanager
 def db(self):
  c=sqlite3.connect(str(self.db_path),timeout=2);c.row_factory=sqlite3.Row
  try:
   with c:yield c
  finally:c.close()
 def bind_identities(self,r):
  # Persistent no-reuse binding. A retired folder cannot inherit another KT ID,
  # even across service restart; old events remain stored, never relabeled.
  changed=False;safe={};candidate=dict(self.identities)
  for k,e in r.items():
   ident=e.get('offer_id');old=candidate.get(k)
   if old is not None and old!=ident:continue
   if ident is not None and old is None:candidate[k]=ident;changed=True
   safe[k]=e
  if changed:
   temp=self.identity_path.with_suffix('.new')
   try:
    fd=os.open(str(temp),os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as f:json.dump(candidate,f);f.flush();os.fsync(f.fileno())
    os.replace(temp,self.identity_path)
    if hasattr(os,'O_DIRECTORY'):
     directory=os.open(str(self.identity_path.parent),os.O_RDONLY|os.O_DIRECTORY)
     try:os.fsync(directory)
     finally:os.close(directory)
   finally:
    if temp.exists():temp.unlink()
  # Publish neither structure until the entire candidate is durable.
  self.identities=candidate;self.registry=safe
 def refresh_registry(self):
  path=self.cfg.get('registry_path')
  if not path:return
  with self.registry_lock:
   try:
    p=pathlib.Path(path)
    if p.is_symlink():return
    st=p.stat();stamp=(st.st_ino,st.st_mtime_ns,st.st_size)
    # Every beacon verifies its token; parse the registry only after a change.
    if stamp==self.registry_stamp or st.st_size>32*1024*1024:return
    with p.open() as f:r=json.load(f)
    if not isinstance(r,dict) or len(r)>20000:return
    for k,e in r.items():
     if not isinstance(k,str) or not re.fullmatch(r'[A-Za-z0-9_ .()-]{1,255}',k) or not isinstance(e,dict):return
     if not isinstance(e.get('name'),str) or len(e['name'])>1024:return
     if e.get('offer_id') is not None and (type(e['offer_id']) is not int or e['offer_id']<=0):return
     if type(e.get('duration',0)) not in (int,float) or not math.isfinite(e.get('duration',0)) or not 0<=e.get('duration',0)<=86400:return
    with self.lock:self.bind_identities(r)
    self.registry_stamp=stamp
   except (OSError,ValueError,TypeError):pass
 def mac(self,value,key=None):return hmac.new(key or self.secret,value.encode(),hashlib.sha256).hexdigest()
 def sign_token(self,payload):
  p=b64(jsonbytes(payload));return p+'.'+self.mac(p)
 def verify_token(self,tok):
  self.refresh_registry()
  try:
   if not isinstance(tok,str) or len(tok)>2048:raise ValueError()
   p,s=tok.split('.');
   if not hmac.compare_digest(s,self.mac(p)):raise ValueError()
   d=json.loads(base64.urlsafe_b64decode(p+'='*(-len(p)%4)))
   if not isinstance(d,dict) or set(d)!={'offer','sid','exp','test'}:raise ValueError()
   if not isinstance(d['offer'],str) or not FOLDER_RE.fullmatch(d['offer']) or d['offer'] in ('.','..'):raise ValueError()
   if d['offer'] not in self.registry and not self.auto_register and (not self.cfg.get('registry_path') or d['offer'] in self.identities):raise ValueError()
   if type(d['exp']) is not int or not int(time.time())<=d['exp']<=int(time.time())+7205:raise ValueError()
   if type(d['test']) is not bool or not isinstance(d['sid'],str) or not re.fullmatch('[a-f0-9]{32}',d['sid']):raise ValueError()
   return d
  except Exception:raise Reject(403)
 def cleanup(self,force=False):
  now=int(time.time())
  with self.lock:
   if not force and now-self.last_cleanup<60:return
  self.store.cleanup(now=now)
  with self.lock:
   self.sessions={k:v for k,v in self.sessions.items() if v['exp']>now};self.pending={k:v for k,v in self.pending.items() if v>now-7200 and k not in self.registry};self.last_cleanup=now
 def validate_event(self,e):
  if not isinstance(e,dict) or set(e)-FIELDS or not {'seq','type'}<=set(e):raise Reject(400)
  if type(e['seq']) is not int or not 1<=e['seq']<=MAX_SEQ or e['type'] not in TYPES:raise Reject(400)
  for k in ['player','form']:
   if k in e and (type(e[k]) is not int or not 0<=e[k]<=7):raise Reject(400)
  for k in ['t','delta']:
   if k in e and (type(e[k]) not in (int,float) or not math.isfinite(e[k]) or not 0<=e[k]<=86400):raise Reject(400)
  for k in ['muted','visible','conscious','preview']:
   if k in e and type(e[k]) is not bool:raise Reject(400)
  if e['type']=='duration' and (type(e.get('t')) not in (int,float) or not 0<e['t']<=86400):raise Reject(400)
  if e['type']=='time' and (not {'t','delta'}<=set(e) or not 0<e['delta']<=10 or e['delta']>e['t']+.01):raise Reject(400)
  if 'kt' in e and (e['type']!='page' or not isinstance(e['kt'],str) or not KT_RE.fullmatch(e['kt'])):raise Reject(400)
  return e
 def ingest(self,body):
  if not isinstance(body,dict) or set(body)!={'token','events'}:raise Reject(400)
  tok=self.verify_token(body['token']);ev=body['events']
  if not isinstance(ev,list) or not 1<=len(ev)<=50:raise Reject(400)
  for e in ev:self.validate_event(e)
  if len({e['seq'] for e in ev})!=len(ev):raise Reject(400)
  if any(e['seq']>self.max_session_events for e in ev):raise Reject(429)
  self.cleanup();now=int(time.time());folder=tok['offer']
  with self.lock:
   entry=self.registry.get(folder)
   if entry is None:
    if folder in self.identities:raise Reject(403)
    if self.auto_register:
     if len(self.registry)>=5000:raise Reject(429)
     entry={'name':folder,'offer_id':None,'offer_name':folder,'selector':'auto-bunny','formSelector':'form','activationSelector':'','discovery':True,'nativeMedia':True}
     self.registry[folder]=entry;self._save_auto_registry()
    else:
     if folder not in self.pending and len(self.pending)>=256:raise Reject(429)
     self.pending[folder]=now
  try:result=self.store.ingest(folder,tok['sid'],tok['test'],ev,tok['exp'])
  except OverflowError:raise Reject(429)
  except ValueError:raise Reject(400)
  if entry is None and self.catalog_socket:
   broker_request(self.catalog_socket,{'op':'refresh','folder':folder},timeout=.15)
   self.refresh_registry();entry=self.registry.get(folder)
  return dict(result,offer_id=entry.get('offer_id') if entry else None,offer_name=entry.get('offer_name',entry['name']) if entry else None,registration='active' if entry else 'pending')
 def csrf_for(self,sid):return self.mac('csrf:'+sid,self.cookie_secret)
 def new_session(self):
  self.cleanup()
  with self.lock:
   if len(self.sessions)>=100:raise Reject(429)
   sid=secrets.token_hex(32);self.sessions[sid]={'exp':int(time.time())+28800};return sid
 def signed_cookie(self,sid):return sid+'.'+self.mac('session:'+sid,self.cookie_secret)
 def authenticate(self,cookie):
  try:
   values=dict(x.strip().split('=',1) for x in cookie.split(';') if '=' in x);sid,sig=values['vsl_session'].split('.')
   if not hmac.compare_digest(sig,self.mac('session:'+sid,self.cookie_secret)):return None
   with self.lock:return sid if self.sessions.get(sid,{}).get('exp',0)>time.time() else None
  except Exception:return None
 def query_value(self,q,key,default=None):
  values=q.get(key)
  if values is None:return default
  if not isinstance(values,list) or len(values)!=1 or not isinstance(values[0],str):raise Reject(400)
  return values[0]
 def date_range(self,q,now=None):
  tz=self.tz;today=datetime.datetime.fromtimestamp(time.time() if now is None else now,tz).date()
  try:
   a=self.query_value(q,'from',today.isoformat());b=self.query_value(q,'to',today.isoformat())
   if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',a) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',b):raise ValueError()
   start=datetime.date.fromisoformat(a);end=datetime.date.fromisoformat(b)
   if start>end or start<today-datetime.timedelta(days=29) or end>today:raise ValueError()
  except (TypeError,ValueError):raise Reject(400,'invalid date range')
  midnight=lambda d:int(datetime.datetime.combine(d,datetime.time(),tzinfo=tz).timestamp())
  return midnight(start),midnight(end+datetime.timedelta(days=1)),{'from':a,'to':b,'timezone':self.tz_name}
 def offer_entry(self,q):
  self.refresh_registry();folder=self.query_value(q,'offer','')
  with self.lock:entry=self.registry.get(folder)
  if entry is None:raise Reject(404,'offer not found')
  return folder,{'key':folder,'offer_id':entry.get('offer_id'),'offer_name':entry.get('offer_name',entry['name']),'status':'active'}
 def offers(self,q):
  self.refresh_registry();start,end,_=self.date_range(q)
  search=self.query_value(q,'q','').strip().casefold()
  if len(search)>256:raise Reject(400)
  try:
   limit=int(self.query_value(q,'limit','12'));offset=int(self.query_value(q,'offset','0'))
   if not 1<=limit<=50 or not 0<=offset<=20000:raise ValueError()
  except (ValueError,TypeError):raise Reject(400)
  only_traffic=self.query_value(q,'traffic','0')=='1';sort=self.query_value(q,'sort','recent')
  if sort not in ('recent','opens','clicks','conversions','sales'):raise Reject(400)
  with self.lock:registry=dict(self.registry)
  dates=self.date_range(q)[2]
  kt=broker_request(self.catalog_socket,{'op':'catalog_traffic','from':dates['from'],'to':dates['to']},timeout=.8) if self.catalog_socket else {'status':'unavailable'}
  kt_offers=kt.get('offers') if kt.get('status')=='ready' and isinstance(kt.get('offers'),dict) else {}
  kt_status=kt.get('status','unavailable')
  if kt_status!='ready' and self.postback_secret:
   kt_offers=self.store.postback_catalog(list(registry),start,end)
   kt_status='ready'
  exact_id=search if search.isascii() and search.isdigit() and any(str(e.get('offer_id'))==search for e in registry.values()) else None
  counts=self.store.catalog(list(registry),start,end,test=self.query_value(q,'test','0')=='1')
  items=[]
  for key,entry in registry.items():
   name=entry.get('offer_name',entry['name']);ident=entry.get('offer_id')
   if exact_id is not None and str(ident)!=exact_id:continue
   if search and search not in str(ident) and search not in name.casefold() and search not in key.casefold():continue
   row=dict(key=key,offer_id=ident,offer_name=name,status='active',**counts.get(key,{'opens':0,'plays':0,'last_seen':None}))
   m=kt_offers.get(key) if isinstance(kt_offers.get(key),dict) else None
   row['keitaro']={k:m.get(k) for k in ('clicks','conversions','sales','rejected')} if m else None
   if only_traffic and not row['opens'] and not (m and (m.get('clicks') or m.get('conversions'))):continue
   items.append(row)
  metric=lambda e,k:(e['keitaro'] or {}).get(k) or 0
  order={'recent':lambda e:(-(e.get('last_seen') or 0),-metric(e,'clicks')),'opens':lambda e:(-e['opens'],-(e.get('last_seen') or 0)),
   'clicks':lambda e:(-metric(e,'clicks'),-e['opens']),'conversions':lambda e:(-metric(e,'conversions'),-metric(e,'clicks')),
   'sales':lambda e:(-metric(e,'sales'),-metric(e,'conversions'))}[sort]
  items.sort(key=lambda e:order(e)+(-(e.get('offer_id') or 0),e['key']))
  sync=broker_request(self.catalog_socket,{'op':'status'},timeout=.6) if self.catalog_socket else {'status':'ready' if self.auto_register else 'unavailable','last_sync':int(time.time())}
  # The full tracker offer list can be large; the daemon refreshes it
  # periodically and on a first visit of a new folder.
  if self.catalog_socket and sync.get('status')!='pending' and time.time()-(sync.get('last_sync') or 0)>300:
   broker_request(self.catalog_socket,{'op':'refresh'},timeout=.6)
  total=len(items)
  return {'items':items[offset:offset+limit],'total':total,'offset':offset,'limit':limit,'has_more':offset+limit<total,'generated_at':int(time.time()),'timezone':self.tz_name,'timezone_label':self.tz_label,'sync':sync,'keitaro_status':kt_status}
 def stats(self,q):
  folder,entry=self.offer_entry(q);start,end,dates=self.date_range(q)
  data=self.store.stats(folder,start,end,test=self.query_value(q,'test','0')=='1')
  return dict(data,offer=entry,range=dates,generated_at=int(time.time()))
 def keitaro(self,q):
  folder,_=self.offer_entry(q);start,end,dates=self.date_range(q)
  result=broker_request(self.catalog_socket,{'op':'traffic','offer':folder,'from':dates['from'],'to':dates['to']},timeout=1.2) if self.catalog_socket else {'status':'unavailable'}
  if result.get('status') not in ('ready','pending','unavailable'):result={'status':'unavailable'}
  if result['status']=='unavailable' and self.postback_secret:
   pb=self.store.postback_traffic(folder,start,end)
   pb['generated_at']=int(time.time())
   return pb
  clicks=result.get('clicks')
  if result['status']!='ready' or type(clicks) is not int or clicks<0:clicks=None
  if result['status']=='ready' and clicks is None:result['status']='unavailable'
  out={'status':result['status'],'clicks':clicks,'generated_at':result.get('generated_at',int(time.time())),'source':result.get('source',self.tracker_name)}
  if out['status']=='ready':
   for k in ('unique_clicks','conversions','leads','sales','rejected','revenue','cost','profit'):
    v=result.get(k);out[k]=v if type(v) in (int,float) and math.isfinite(v) else None
   out['daily']=[d for d in result.get('daily') or [] if isinstance(d,dict)][:31]
  return out
 def leads(self,q):
  # Tracker conversions joined to linked sessions by click ID.
  folder,_=self.offer_entry(q);start,end,dates=self.date_range(q)
  now_ts=time.time()
  today=datetime.datetime.now(self.tz).date().isoformat()
  end_today=int(datetime.datetime.combine(datetime.datetime.now(self.tz).date()+datetime.timedelta(days=1),datetime.time(),tzinfo=self.tz).timestamp())
  result=broker_request(self.catalog_socket,{'op':'conversions','offer':folder,'from':dates['from'],'to':today},timeout=1.2) if self.catalog_socket else {'status':'unavailable'}
  if result.get('status')=='unavailable' and self.postback_secret:
   result=self.store.postback_conversions(folder,start,end_today)
  status=result.get('status')
  if status!='ready' or not isinstance(result.get('items'),list):
   return {'status':status if status in ('pending','unavailable') else 'unavailable','generated_at':int(now_ts)}
  best={};rank={'s':3,'l':2,'r':1,'o':0}
  for item in result['items']:
   if isinstance(item,list) and len(item)==2 and isinstance(item[0],str) and item[1] in rank:
    if rank[item[1]]>rank.get(best.get(item[0]),-1):best[item[0]]=item[1]
  rows=self.store.attribution(folder,start,end,test=self.query_value(q,'test','0')=='1')
  labels=[('none','Не включали')]+[('%d-%d'%(a,min(b,100)),'%d–%d%%'%(a,min(b,100))) for a,b in DEPTH_BUCKETS]+[('unknown','Без длительности')]
  buckets={k:{'key':k,'label':v,'sessions':0,'conversions':0,'sales':0,'rejected':0} for k,v in labels}
  groups={k:{'sessions':0,'conversions':0,'sales':0} for k in ('completed','not_completed','form_seen','form_not_seen')}
  seen=set();linked=0
  for kt,played,depth,completed,form in rows:
   if not played:key='none'
   elif depth is None:key='unknown'
   else:key=next('%d-%d'%(a,min(b,100)) for a,b in DEPTH_BUCKETS if a<=depth<b)
   st=best.get(kt);b=buckets[key];b['sessions']+=1
   conv=st in ('s','l','r') and kt not in seen
   if conv:
    seen.add(kt);linked+=1;b['conversions']+=1;b['sales']+=int(st=='s');b['rejected']+=int(st=='r')
   for g,on in (('completed' if completed else 'not_completed',bool(played) and depth is not None),('form_seen' if form&1 else 'form_not_seen',True)):
    if on:groups[g]['sessions']+=1;groups[g]['conversions']+=int(conv);groups[g]['sales']+=int(conv and st=='s')
  for b in list(buckets.values())+list(groups.values()):
   b['cr']=round(100*b['conversions']/b['sessions'],2) if b['sessions'] else None
  if not buckets['unknown']['sessions']:del buckets['unknown']
  return {'status':'ready','linked_sessions':len(rows),'conversions_total':sum(1 for v in best.values() if v!='o'),'conversions_linked':linked,
   'truncated':bool(result.get('truncated')),'buckets':list(buckets.values()),'groups':groups,'range':dates,'generated_at':int(time.time())}
 def _resolve_offer_key(self,raw):
  if not isinstance(raw,str) or not raw:return None
  with self.lock:
   if raw in self.registry:return raw
   for k,e in self.registry.items():
    if isinstance(e,dict) and str(e.get('offer_id'))==raw:return k
   if self.auto_register and FOLDER_RE.fullmatch(raw) and raw not in ('.','..') and raw not in self.identities:
    self.registry[raw]={'name':raw,'offer_id':None,'offer_name':raw,'selector':'auto-bunny','formSelector':'form','activationSelector':'','discovery':True,'nativeMedia':True}
    self._save_auto_registry()
    return raw
  return None
 def postback(self,params,header_secret=''):
  if not self.postback_secret:raise Reject(404)
  sec=str(params.get('secret') or header_secret or '')
  if not sec or not hmac.compare_digest(sec,self.postback_secret):raise Reject(403,'invalid postback secret')
  click_id=''
  for k in ('subid','sub_id','clickid','click_id','cid'):
   v=params.get(k)
   if isinstance(v,str) and v:click_id=v;break
  if not KT_RE.fullmatch(click_id):raise Reject(400,'invalid click_id')
  offer_raw=''
  for k in ('offer','offer_id','campaign'):
   v=params.get(k)
   if isinstance(v,str) and v:offer_raw=v;break
   if isinstance(v,int):offer_raw=str(v);break
  offer_key=self._resolve_offer_key(offer_raw)
  if not offer_key:raise Reject(404,'offer not found')
  st_raw=str(params.get('status','lead')).strip().lower()
  st=POSTBACK_STATUS.get(st_raw)
  if not st:raise Reject(400,'invalid status')
  def _num(name):
   v=params.get(name)
   if v is None or v=='':return None
   try:x=float(v)
   except (TypeError,ValueError):raise Reject(400,'invalid '+name)
   if not math.isfinite(x) or abs(x)>1e9:raise Reject(400,'invalid '+name)
   return x
  payout=_num('payout')
  if payout is None:payout=_num('revenue')
  cost=_num('cost')
  ts=None
  if params.get('ts') not in (None,''):
   ts=_num('ts')
   if ts is not None and ts<=0:raise Reject(400,'invalid ts')
  try:return self.store.record_postback(offer_key,click_id,st,payout=payout,cost=cost,ts=ts)
  except OverflowError:raise Reject(429)
  except ValueError:raise Reject(400)
 def public_token(self,q):
  if not self.public_token_origins:raise Reject(404)
  offer=self.query_value(q,'offer','')
  if not offer or not FOLDER_RE.fullmatch(offer) or offer in ('.','..'):raise Reject(400,'invalid offer')
  self.refresh_registry()
  with self.lock:
   if offer not in self.registry and not self.auto_register:raise Reject(404,'offer not found')
   if offer in self.identities and offer not in self.registry:raise Reject(403)
  exp=int(time.time())+7200
  return {'token':self.sign_token({'offer':offer,'sid':secrets.token_hex(16),'exp':exp,'test':False}),'endpoint':'/_vsl/events','exp':exp}
 def summary(self,days=7,test=False):
  # Compatibility endpoint for existing operator diagnostics. V2 charts use stats.
  self.refresh_registry();today=datetime.datetime.now(self.tz).date()
  q={'from':[(today-datetime.timedelta(days=min(30,max(1,days))-1)).isoformat()],'to':[today.isoformat()]}
  start,end,_=self.date_range(q);rows=[];totals={'sessions':0,'plays':0,'conscious':0,'watch_seconds':0}
  with self.lock:registry=dict(self.registry)
  for key,e in registry.items():
   data=self.store.stats(key,start,end,test=test);m=data['metrics'];charts=data['charts']
   row={'name':e['name'],'offer_id':e.get('offer_id'),'offer_name':e.get('offer_name',e['name']),'sessions':m['opens'],'plays':m['plays'],'conscious':m['conscious'],'watch_seconds':m['watch_seconds'],'form_visible':m['form_views'],'form_dom':m.get('form_dom',0),'form_focus':m.get('form_focus',0),'form_submit':m.get('form_submit',0),'video_open_pct':m['play_rate'],'form_visible_pct':m['form_rate'],'form_submit_pct':round(100*m.get('form_submit',0)/m['opens'],2) if m['opens'] else None,'watched_depth_pct':m['median_depth_pct'],'duration':m['median_duration'] or 0,'duration_known_sessions':charts['retention']['sample_size'],'exit_sessions':charts['exits']['sample_size'],'retention':[{'start':x['progress']-.5,'end':x['progress']+.5,'sessions':x['viewers']} for x in charts['retention']['points']],'exits':[{'start':x['start'],'end':x['end'],'sessions':x['count']} for x in charts['exits']['bins']]}
   rows.append(row)
   for k in totals:totals[k]+=row[k]
  return {'days':days,'test':test,'totals':totals,'offers':rows,'generated_at':int(time.time()),'limitations':{'session':'random_page_not_person','depth':'median_actual_union_over_duration','exit':'confirmed_leave_end_expired_or_idle90s'}}


class Handler(http.server.BaseHTTPRequestHandler):
 server_version='VSL';sys_version='';protocol_version='HTTP/1.0'
 def log_message(self,*args):pass
 def setup(self):super().setup();self.connection.settimeout(10)
 @property
 def app(self):return self.server.app
 def reply(self,code,body=b'',ctype='application/json',headers=None):
  if isinstance(body,(dict,list)):body=jsonbytes(body)
  if isinstance(body,str):body=body.encode()
  headers=dict(headers or {})
  self.send_response(code);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control',headers.pop('Cache-Control','no-store'));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','same-origin');self.send_header('X-Frame-Options','DENY')
  self.send_header('Content-Security-Policy',csp(headers.pop('X-Style-Nonce',None)))
  for k,v in headers.items():self.send_header(k,v)
  self.end_headers();self.wfile.write(body)
 def page(self,name,csrf,headers=None):
  # React Aria (HeroUI) injects two small <style> elements (press touch-action,
  # overlay scroll lock); it reads this per-response nonce from <meta name="csp-nonce">.
  # Scripts stay 'self' only.
  nonce=secrets.token_urlsafe(18)
  html=(WEB/'app'/name).read_text(encoding='utf-8').replace('{{CSRF}}',csrf).replace('{{NONCE}}',nonce)
  # no-transform: Cloudflare must not inject its analytics <script> (blocked by script-src 'self').
  return self.reply(200,html,'text/html; charset=utf-8',dict(headers or {},**{'X-Style-Nonce':nonce,'Cache-Control':'no-store, no-transform'}))
 def origin_ok(self,allow_list=None):
  origin=self.headers.get('Origin');host=self.headers.get('Host','');scheme='https' if self.app.cfg.get('secure_cookie',True) else 'http'
  if origin==scheme+'://'+host:return True
  if allow_list and origin and ('*' in allow_list or origin in allow_list):return True
  return False
 def cors_headers(self,allow_list):
  origin=self.headers.get('Origin')
  if not origin or not allow_list:return {}
  if '*' in allow_list or origin in allow_list:
   return {'Access-Control-Allow-Origin':origin,'Access-Control-Allow-Methods':'GET, POST, OPTIONS','Access-Control-Allow-Headers':'Content-Type','Vary':'Origin'}
  return {}
 def do_OPTIONS(self):
  path=urllib.parse.urlsplit(self.path).path;path=path.removeprefix('/_vsl') if path.startswith('/_vsl/') else path
  if path=='/events' and self.app.cors_origins:
   return self.reply(204,b'',headers=self.cors_headers(self.app.cors_origins))
  if path=='/token' and self.app.public_token_origins:
   return self.reply(204,b'',headers=self.cors_headers(self.app.public_token_origins))
  self.reply(403,{'error':'forbidden'})
 def body(self,allow_empty=False):
  if self.headers.get('Transfer-Encoding'):raise Reject(400)
  try:n=int(self.headers.get('Content-Length','0'))
  except ValueError:raise Reject(400)
  if n>32768:raise Reject(413)
  if n==0 and allow_empty:return b''
  if n<=0:raise Reject(400)
  return self.rfile.read(n)
 def cookie(self,name,value,maxage):
  return name+'='+value+'; Path=/_vsl/; Max-Age='+str(maxage)+'; HttpOnly; SameSite=Strict'+('; Secure' if self.app.cfg.get('secure_cookie',True) else '')
 def do_GET(self):
  try:self.get()
  except Reject as e:self.reply(e.code,{'error':e.message})
  except Exception:self.reply(503,{'error':'temporarily unavailable'})
 def get(self):
  u=urllib.parse.urlsplit(self.path);path=u.path.removeprefix('/_vsl') if u.path.startswith('/_vsl/') else u.path;sid=self.app.authenticate(self.headers.get('Cookie',''))
  if path=='/health':return self.reply(200,{'ok':True})
  if path=='/api/meta':return self.reply(200,self.app.meta())
  if path=='/token':
   if not self.origin_ok(self.app.public_token_origins):raise Reject(403)
   q=urllib.parse.parse_qs(u.query,keep_blank_values=True)
   return self.reply(200,self.app.public_token(q),headers=self.cors_headers(self.app.public_token_origins))
  if path in ('/api/postback','/postback'):
   q={k:v[0] for k,v in urllib.parse.parse_qs(u.query,keep_blank_values=True).items() if v}
   return self.reply(200,self.app.postback(q,self.headers.get('X-Postback-Secret','')))
  assets={'/client.js':'application/javascript','/client-core.js':'application/javascript','/bunny-bridge.js':'application/javascript','/embed.js':'application/javascript','/favicon.svg':'image/svg+xml','/favicon.ico':'image/x-icon','/apple-touch-icon.png':'image/png'}
  if path in assets:
   f=WEB/path[1:]
   if not f.is_file():raise Reject(404)
   # Versioned URLs (include.php adds ?v=<release>) may be cached by browsers.
   cache='public, max-age=604800, immutable' if re.fullmatch(r'v=[0-9a-f]{8,40}',u.query or '') else 'no-cache'
   return self.reply(200,f.read_bytes(),assets[path],{'Cache-Control':cache})
  # Panel build (app/, Vite): content-hashed file names never change meaning.
  m=re.fullmatch(r'/app/assets/([A-Za-z0-9_-]{1,80}\.(js|css|woff2|svg|png))',path)
  if m:
   f=WEB/'app'/'assets'/m.group(1)
   if not f.is_file():raise Reject(404)
   return self.reply(200,f.read_bytes(),APP_TYPES[m.group(2)],{'Cache-Control':'public, max-age=31536000, immutable'})
  if path=='/login':
   if sid:return self.reply(302,headers={'Location':'/_vsl/dashboard'})
   nonce=secrets.token_hex(24);exp=str(int(time.time())+600);v=nonce+'.'+exp;token=v+'.'+self.app.mac('login:'+v,self.app.cookie_secret)
   return self.page('login.html',token,{'Set-Cookie':self.cookie('vsl_login',token,600)})
  if path=='/dashboard':
   if not sid:return self.reply(302,headers={'Location':'/_vsl/login'})
   return self.page('dashboard.html',self.app.csrf_for(sid))
  if path in ('/api/offers','/api/stats','/api/keitaro','/api/tracker','/api/leads'):
   if not sid:raise Reject(401)
   q=urllib.parse.parse_qs(u.query,keep_blank_values=True)
   fn={'/api/offers':self.app.offers,'/api/stats':self.app.stats,'/api/keitaro':self.app.keitaro,'/api/tracker':self.app.keitaro,'/api/leads':self.app.leads}[path]
   return self.reply(200,fn(q))
  if path=='/api/summary':
   if not sid:raise Reject(401)
   q=urllib.parse.parse_qs(u.query)
   try:days=int(q.get('days',['7'])[0])
   except ValueError:raise Reject(400)
   return self.reply(200,self.app.summary(min(30,max(1,days)),q.get('test',['0'])[0]=='1'))
  raise Reject(404)
 def do_POST(self):
  try:self.post()
  except Reject as e:self.reply(e.code,{'error':e.message})
  except (ValueError,UnicodeError,TypeError):self.reply(400,{'error':'invalid request'})
  except Exception:self.reply(503,{'error':'temporarily unavailable'})
 def post(self):
  path=urllib.parse.urlsplit(self.path).path;path=path.removeprefix('/_vsl') if path.startswith('/_vsl/') else path
  if path in ('/api/postback','/postback'):
   body=self.body(allow_empty=True)
   ctype=self.headers.get('Content-Type','').split(';')[0].strip().lower()
   params={k:v[0] for k,v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query,keep_blank_values=True).items() if v}
   if body:
    if ctype=='application/json':
     parsed=json.loads(body)
     if not isinstance(parsed,dict):raise Reject(400)
     params.update(parsed)
    elif ctype=='application/x-www-form-urlencoded':
     for k,v in urllib.parse.parse_qs(body.decode(),keep_blank_values=True).items():
      if v:params[k]=v[0]
    else:
     raise Reject(400)
   return self.reply(200,self.app.postback(params,self.headers.get('X-Postback-Secret','')))
  allow=self.app.cors_origins if path=='/events' else None
  if not self.origin_ok(allow):raise Reject(403)
  body=self.body(allow_empty=path in ('/api/sync','/logout'));sid=self.app.authenticate(self.headers.get('Cookie',''))
  if path=='/events':
   if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise Reject(400)
   return self.reply(200,self.app.ingest(json.loads(body)),headers=self.cors_headers(self.app.cors_origins))
  if path=='/login':
   if self.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':raise Reject(400)
   fields=urllib.parse.parse_qs(body.decode());token=fields.get('csrf',[''])[0]
   try:
    nonce,exp,sig=token.split('.');v=nonce+'.'+exp
    if not hmac.compare_digest(sig,self.app.mac('login:'+v,self.app.cookie_secret)) or not time.time()<int(exp)<=time.time()+605:raise ValueError()
    cookies=dict(x.strip().split('=',1) for x in self.headers.get('Cookie','').split(';') if '=' in x)
    if not hmac.compare_digest(cookies.get('vsl_login',''),token):raise ValueError()
   except Exception:raise Reject(403,'login expired')
   password=fields.get('password',[''])[0]
   if len(password)>200:raise Reject(403,'invalid password')
   with self.app.lock:
    now=time.time()
    while self.app.attempts and self.app.attempts[0]<now-900:self.app.attempts.popleft()
    if len(self.app.attempts)>=10:raise Reject(429)
    self.app.attempts.append(now)
   hashed=hashlib.scrypt(password.encode(),salt=bytes.fromhex(self.app.cfg['password_salt']),n=16384,r=8,p=1,dklen=32).hex()
   if not hmac.compare_digest(hashed,self.app.cfg['password_hash']):raise Reject(403,'invalid password')
   sid=self.app.new_session();return self.reply(303,headers={'Location':'/_vsl/dashboard','Set-Cookie':self.cookie('vsl_session',self.app.signed_cookie(sid),28800)})
  if path in ['/api/diagnostic-token','/api/sync','/logout']:
   if not sid:raise Reject(401)
   if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),self.app.csrf_for(sid)):raise Reject(403)
   if path=='/api/sync':
    result=broker_request(self.app.catalog_socket,{'op':'refresh'},timeout=1.2)
    if result.get('status')=='unavailable':raise Reject(503,'catalog temporarily unavailable')
    return self.reply(202,{'status':'pending'})
   if path=='/logout':
    with self.app.lock:self.app.sessions.pop(sid,None)
    return self.reply(200,{'ok':True},headers={'Set-Cookie':self.cookie('vsl_session','',0)})
   self.app.refresh_registry();d=json.loads(body)
   if not isinstance(d,dict) or set(d)!={'offer'} or d['offer'] not in self.app.registry:raise Reject(400)
   return self.reply(200,{'token':self.app.sign_token({'offer':d['offer'],'sid':secrets.token_hex(16),'exp':int(time.time())+7200,'test':True})})
  raise Reject(404)

class BoundedServer(http.server.ThreadingHTTPServer):
 # Burst traffic waits in the kernel backlog instead of being dropped: the
 # accept loop blocks on a free worker; only a stuck server sheds load.
 daemon_threads=True;block_on_close=True;allow_reuse_address=True;request_queue_size=256
 def __init__(self,*a,**kw):self.slots=threading.BoundedSemaphore(24);super().__init__(*a,**kw)
 def process_request(self,request,address):
  if not self.slots.acquire(timeout=8):request.close();return
  try:super().process_request(request,address)
  except Exception:self.slots.release();raise
 def server_close(self):
  super().server_close()
  if hasattr(self,'app'):self.app.close()
 def process_request_thread(self,request,address):
  try:super().process_request_thread(request,address)
  finally:self.slots.release()
def make_server(app,port=18876,host='127.0.0.1'):
 s=BoundedServer((host,port),Handler);s.app=app;return s
if __name__=='__main__':
 os.umask(0o077)
 cfg=json.load(open(os.environ['VSL_CONFIG']))
 if os.environ.get('VSL_DB_PATH'):cfg['db_path']=os.environ['VSL_DB_PATH']
 app=App(cfg)
 make_server(app,port=int(os.environ.get('VSL_PORT','18876')),host=os.environ.get('VSL_HOST','127.0.0.1')).serve_forever()
