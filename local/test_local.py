import os,tempfile,datetime as dt
with tempfile.TemporaryDirectory() as tmp:
 os.environ['APPDATA']=tmp
 import server as s
 s.today=lambda:dt.date(2027,1,1)
 v=dict(name='예시',car='00가0000',phone='01000000000',days=[1,2,3,4,5])
 assert len(s.months())==24
 s.act(dict(v,action="rule"))
 s.today=lambda:dt.date(2027,1,31)
 s.now=lambda:dt.datetime(2027,1,31,12,0,tzinfo=s.tz)
 s.monthrun(s.today());s.monthrun(s.today())
 assert len(s.db['queue'])==20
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
 from client import Client,Issue
 from unittest.mock import patch
 import json
 c=Client(s.Path(tmp));c.key='test'
 with patch('urllib.request.build_opener') as opener,patch('time.sleep'):
  opener.return_value.open.return_value.__enter__.return_value.read.return_value=b'{}'
  c.reserve(dict(v,date='2027-02-02'))
  req=opener.return_value.open.call_args.args[0]
  assert req.method=='POST' and req.host=='api-car.apti.co.kr'
  assert json.loads(req.data)==dict(carNoInformation=v['car'],visitDate='20270202',visitPhoneNo=v['phone'])
  hdrs={k.lower():val for k,val in req.header_items()}
  assert hdrs['mbl-token']=='test' and 'content-type' in hdrs
  assert not any(k in hdrs for k in ('adid-idfa','push-token','finger-push-token'))
  c.cancel('test123')
  req=opener.return_value.open.call_args.args[0]
  assert req.method=='PUT' and req.full_url.endswith('/reservation/test123')
  hdrs={k.lower():val for k,val in req.header_items()}
  assert 'content-type' not in hdrs and not any(k in hdrs for k in ('adid-idfa','push-token','finger-push-token'))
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
