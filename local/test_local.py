import os,tempfile,datetime as dt
with tempfile.TemporaryDirectory() as tmp:
 os.environ['APPDATA']=tmp
 import server as s
 s.today=lambda:dt.date(2027,1,1)
 v=dict(name='예시',car='00가0000',phone='01000000000',days=[1,2,3,4,5])
 assert len(s.months())==24
 s.act(dict(v,action="rule"))
 s.today=lambda:dt.date(2027,1,31)
 s.now=lambda:dt.datetime(2027,1,31,12,31,tzinfo=s.tz)
 s.monthrun(s.today());s.monthrun(s.today())
 assert len(s.db['queue'])==20 and 0<=s.db['parking_month_jitter']['minute']<=30
 s.act(dict(v,action="plan",start="2027-02-01",end="2027-02-28"))
 assert len(s.db['queue'])==20
 s.act(dict(action='import',csv='월,총액,수도료\n2027-01,321000,10000'))
 assert s.importrows(s.csvdata())[0][1]['items']['수도료']==10000
 s.client.call=lambda url:{'billYm':'202701','monthFee':321000} if 'home' in url else {'detail':[dict(itemName='수도료',fee=10000)]}
 assert s.client.fees('2027-01')['items']=={'수도료':10000}
 s.client.call=lambda url:{'remainTime':125,'carListResDtoList':[]}
 assert s.client.parking('202701')==([], '2시간 05분')
 s.db['pending']=['필수 항목 테스트']
 s.act(dict(action='change',labels=s.db['pending'],remember=True))
 assert ['필수 항목 테스트'] in s.db['terms']
 assert 'login_data' not in s.state()
 print('ok')
with tempfile.TemporaryDirectory() as tmp:
 from client import Client,Issue,parse_retry_after
 from unittest.mock import patch
 import io,json,time,urllib.error,alert_notice,billing_notice
 c=Client(s.Path(tmp));c.key='test'
 with patch('urllib.request.build_opener') as opener,patch('time.sleep') as slp:
  opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
  c.reserve(dict(v,date='2027-02-02'))
  req=opener.return_value.open.call_args.args[0]
  assert req.method=='POST' and req.host=='api-car.apti.co.kr'
  assert json.loads(req.data)==dict(carNoInformation=v['car'],visitDate='20270202',visitPhoneNo=v['phone'])
  hdrs={k.lower():val for k,val in req.header_items()}
  assert hdrs['mbl-token']=='test' and 'content-type' in hdrs
  assert not any(k in hdrs for k in ('adid-idfa','push-token','finger-push-token'))
  c.cancel('test123')
  # Second call must sleep with 5.5-8.0s jitter
  assert slp.called and 5.4<=slp.call_args.args[0]<=8.1
  req=opener.return_value.open.call_args.args[0]
  assert req.method=='PUT' and req.full_url.endswith('/reservation/test123')
  hdrs={k.lower():val for k,val in req.header_items()}
  assert 'content-type' not in hdrs and not any(k in hdrs for k in ('adid-idfa','push-token','finger-push-token'))
 # 401 / 403 / 429 Retry-After / Circuit Breaker / guard.json persistence tests
 events=[]
 def mk_err(code,body=b'{}',hdrs=None):
  return urllib.error.HTTPError('https://api-main.apti.co.kr/x',code,'err',hdrs or {},io.BytesIO(body))
 with tempfile.TemporaryDirectory() as gtmp:
  gp=s.Path(gtmp)
  c2=Client(gp,on_event=lambda *a:events.append(a));c2.key='tok'
  # 401 drops session, emits auth_401, does not trip 403 or cool
  with patch('urllib.request.build_opener') as op,patch('time.sleep'):
   op.return_value.open.side_effect=mk_err(401)
   try:c2.call('/api/v2/manage/home');assert False
   except Issue:pass
  assert c2.key=='' and not c2.blocked_403 and c2.cool==0 and events[-1][0]=='auth_401'
  # 429 with Retry-After > 1h persists to guard.json
  assert parse_retry_after('7200')==7200.0
  assert 55<=parse_retry_after('Sat, 02 Jan 2027 00:01:00 GMT',now_ts=dt.datetime(2027,1,2,0,0,tzinfo=dt.timezone.utc).timestamp())<=65
  c2.key='tok'
  with patch('urllib.request.build_opener') as op,patch('time.sleep'):
   op.return_value.open.side_effect=mk_err(429,hdrs={'Retry-After':'5400'})
   try:c2.call('/api/v2/manage/home');assert False
   except Issue:pass
  assert c2.cool>=time.time()+5390 and events[-1][0]=='rate_limit'
  # Reloading client from disk preserves cooldown
  c2_reloaded=Client(gp)
  assert c2_reloaded.cool>=time.time()+5390 and c2_reloaded.rate_limit_streak==1
  # 403 sets blocked_403 and pause_auto=True, blocks further calls until login
  c3=Client(s.Path(gtmp)/'sub403',on_event=lambda *a:events.append(a))
  (s.Path(gtmp)/'sub403').mkdir(exist_ok=True);c3.key='tok'
  with patch('urllib.request.build_opener') as op,patch('time.sleep'):
   op.return_value.open.side_effect=mk_err(403,b'<html>blocked</html>')
   try:c3.call('/api/v2/manage/home');assert False
   except Issue:pass
  assert c3.blocked_403 is True and events[-1][0]=='blocked_403' and events[-1][4] is True
  try:c3.call('/api/v2/manage/home');assert False
  except Issue as e:assert '403' in str(e)
  # Circuit breaker: 3 consecutive 500s -> cooldown + circuit_breaker event; 5 -> pause_auto
  c4=Client(s.Path(gtmp)/'subcb',on_event=lambda *a:events.append(a))
  (s.Path(gtmp)/'subcb').mkdir(exist_ok=True);c4.key='tok'
  with patch('urllib.request.build_opener') as op,patch('time.sleep'):
   op.return_value.open.side_effect=mk_err(500)
   for idx in range(3):
    try:c4.call('/api/v2/manage/home');assert False
    except Issue:pass
  assert c4.consecutive_failures==3 and c4.cool>=time.time()+3590 and events[-1][0]=='circuit_breaker' and events[-1][4] is False
  c4.cool=0
  with patch('urllib.request.build_opener') as op,patch('time.sleep'):
   op.return_value.open.side_effect=mk_err(500)
   for idx in range(2):
    c4.cool=0
    try:c4.call('/api/v2/manage/home');assert False
    except Issue:pass
  assert c4.consecutive_failures==5 and c4.cool>=time.time()+21590 and events[-1][4] is True
  # Recovery resets failure counters
  c4.cool=0
  with patch('urllib.request.build_opener') as op,patch('time.sleep'):
   op.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"ok":true}'
   c4.call('/api/v2/manage/home')
  assert c4.consecutive_failures==0 and c4.rate_limit_streak==0
 # Jitter checks: next_due and billing_notice.schedule_due
 due=s.next_due(6);now_t=time.time()
 assert now_t+6*3600-1205<=due<=now_t+6*3600+1205
 bdb={'monthly_billing':{'enabled':True,'processed_month':'2026-11','attempted':''}}
 billing_notice.schedule_due(bdb,dt.datetime(2027,1,20,11,0,tzinfo=s.tz))
 jm=bdb['monthly_billing']['jitter_minute'];assert 5<=jm<=55
 assert billing_notice.schedule_due(bdb,dt.datetime(2027,1,20,11,jm-1,tzinfo=s.tz)) is False
 assert billing_notice.schedule_due(bdb,dt.datetime(2027,1,20,11,jm,tzinfo=s.tz)) is True
 # Alert deduplication test
 adb={}
 t0=dt.datetime(2027,1,2,12,0,0,tzinfo=s.tz)
 a1=alert_notice.record(adb,'error','오류','메시지1',now_fn=lambda:t0)
 a2=alert_notice.record(adb,'error','오류','메시지2',now_fn=lambda:t0+dt.timedelta(minutes=3))
 a3=alert_notice.record(adb,'rate_limit','제한','1시간',cooldown_until=t0.timestamp()+3600,now_fn=lambda:t0+dt.timedelta(minutes=3))
 assert a1 is not None and a2 is None and a3 is not None and a3['id']>a1['id'] and a3['cooldown_until']
 s.root=s.Path(tmp);s.path=s.root/'state.json';s.db=s.initial();s.db['provider_paused']=False
 s.today=lambda:dt.date(2027,2,1)
 class Fake:
  key='test'
  policy={}
  def __init__(self):self.rows=[];self.calls=[]
  def parking(self,m):return self.rows.copy(),''
  def reserve(self,r):
   self.calls.append('book')
   self.rows.append(dict(car=r['car'],date=r['date'],id=str(len(self.calls)),canCancel=True))
  def cancel(self,rid):
   self.calls.append('cancel')
   self.rows=[r for r in self.rows if r['id']!=rid]
 s.client=f=Fake()
 def run(a,rows):
  assert s.gate.acquire()
  s.batch(a,rows)
 x=dict(v,start='2027-02-01',end='2027-02-03',confirmed=True)
 entries=s.prepare('book',x)
 run('book',entries);run('book',entries)
 assert f.calls==['book']*3 and len(s.db['queue'])==3
 sel=s.prepare('cancel',dict(confirmed=True,ids=['1','2'],snapshot=[list(s.identity(r)) for r in f.rows[:2]]))
 f.rows[0]['date']='2027-02-10';run('cancel',sel);assert len(f.calls)==3
 f.rows[0]['date']='2027-02-01';run('cancel',sel)
 assert len(f.rows)==1 and f.calls[-2:]==['cancel','cancel']
 f.reserve=lambda r:None
 run('book',entries)
 assert s.db['queue']['00가0000@2027-02-01']['status']=='결과 확인 필요'
 assert s.db['queue']['00가0000@2027-02-02']['status']=='취소 확인'
 s.act(dict(action='remove',group='queue',key='00가0000@2027-02-01'))
 assert '00가0000@2027-02-01' not in s.db['queue']
 s.act(dict(action='public-energy-import',months={'2027-01':{'source':'서울시 통합정보마당 부과명세서','categories':{'electricity':{'feeAvg':62000,'usageAvg':350},'water':{'feeAvg':22000,'usageAvg':18.5}},'summary':{'avgFee':84000,'compAvg':20}}}))
 assert s.db['public_energy_benchmarks']['2027-01']['categories']['water']['feeAvg']==22000
 print('batch checks passed')
