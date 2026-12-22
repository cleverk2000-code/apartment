"""Opt-in account access. No redirects, credential logging or automatic login retries."""
import json, time, urllib.request, urllib.error, threading, os, re
from pathlib import Path
class Issue(Exception):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kw):return None
class Client:
 def __init__(self,root):
  self.file=root/'account.json'
  self.login_data=json.loads(self.file.read_text()) if self.file.exists() else {}
  self.last=0
  self.cool=0
  self.key=''
 def clear(self):
  self.key='';self.login_data={};self.file.unlink(missing_ok=True)
 def call(self,path,body=None,method=None):
  if time.time()<self.cool:raise Issue('요청 제한 중 · 한 시간 뒤 확인하세요')
  time.sleep(max(0,self.last+5-time.monotonic()))
  self.last=time.monotonic()
  headers={'Accept':'application/json','Content-Type':'application/json','User-Agent':'HA-Apartment-Local/1.1'}
  if self.key:headers['mbl-token']=self.key
  parking=path.startswith('/api/parking/')
  host='https://api-car.apti.co.kr' if parking else 'https://api-main.apti.co.kr'
  if parking and not self.key:raise Issue("아파트아이 재로그인이 필요합니다")
  req=urllib.request.Request(host+path,method=method,data=None if body is None else json.dumps(body).encode(),headers=headers)
  try:
   with urllib.request.build_opener(NoRedirect()).open(req,timeout=18) as res:
    raw=res.read(2000000);data=json.loads(raw) if raw else {}
  except urllib.error.HTTPError as e:
   if e.code in (401,403):
    self.key='';raise Issue('인증 만료 또는 접근 거부 · 재로그인을 확인하세요')
   if e.code in (429,503):
    self.cool=time.time()+3600;raise Issue('서비스 요청 제한 · 1시간 중단')
   raise Issue('조회 중단 · HTTP '+str(e.code))
  except Exception:raise Issue('서버 연결 또는 응답 형식을 확인하세요')
  if isinstance(data,dict) and (data.get('success') is False or data.get('status') in [401,403]):
   self.key='';raise Issue('인증 또는 조회 실패 · 계정을 확인하세요')
  return data
 def login(self,x):
  saved=self.login_data
  phone=x.get('id') or saved.get('id','')
  password=x.get('pw') or saved.get('pw','')
  if not re.fullmatch('010[0-9]{8}',phone) or not password:raise Issue('아파트아이 휴대폰 계정을 먼저 설정하세요')
  self.key=''
  res=self.call('/api/v2/login/phone',dict(id=phone,password=password,plainText=password))
  if not isinstance(res,dict) or not res.get('mblToken'):raise Issue('로그인 실패 · 아파트아이 계정 또는 인증 방식을 확인하세요')
  self.key=res['mblToken']
  if x.get('id'):
   if x.get('remember'):
    self.login_data=dict(id=phone,pw=password)
    temp=self.file.with_suffix('.tmp')
    temp.write_text(json.dumps(self.login_data));os.chmod(temp,0o600);temp.replace(self.file)
   else:self.login_data={};self.file.unlink(missing_ok=True)
 def fees(self,m):
  ym=m.replace('-','')
  h=self.call('/api/v2/manage/home/'+ym)
  if not isinstance(h,dict) or 'monthFee' not in h or str(h.get('billYm','')).replace('-','')!=ym:raise Issue(m+' 고지월 또는 금액 미확인')
  d=self.call('/v3/api/management-fee/history/'+ym)
  if not isinstance(d,dict) or not isinstance(d.get('detail'),list) or str(d.get('billYm',ym)).replace('-','')!=ym:raise Issue(m+' 상세 내역 미확인')
  items={str(i['itemName']):i['fee'] for i in d['detail'] if isinstance(i,dict) and i.get('itemName') and i.get('fee') is not None}
  return dict(month=m,total=h['monthFee'],items=items)
 def parking(self,month):
  data=self.call('/api/parking/v2/visit?basedMonth='+month)
  if not isinstance(data,dict):raise Issue("예약 목록 형식 미확인")
  rows=next((data[k] for k in ('reservationVisitCarList','visitCarList','carListResDtoList') if isinstance(data.get(k),list)),None)
  if rows is None:raise Issue("예약 목록을 확인할 수 없습니다")
  visits=[]
  for row in rows:
   if not isinstance(row,dict):raise Issue("예약 항목 형식 미확인")
   car=''.join(str(row.get('carNoInformation') or '').split())
   digits=re.sub('[^0-9]','',str(row.get('visitDate') or ''))[:8]
   date=digits[:4]+'-'+digits[4:6]+'-'+digits[6:] if len(digits)==8 else ''
   rid=str(row.get('reservationVisitCarId') or row.get('visitCarId') or '')
   kind=str(row.get('visitType') or '')
   used=any(row.get(k) for k in ('carInDate','carOutDate','entryAt','exitAt','inDate','outDate'))
   if row.get('cancelYn')=='Y' or row.get('cancelDate') or row.get('cancelled') is True:continue
   if kind=='O':continue
   if not car or not date:raise Issue("예약 차량 또는 날짜 미확인 · 전송 중단")
   visits.append(dict(car=car,date=date,kind=kind,id=rid,canCancel=bool(not used and re.fullmatch('[a-zA-Z0-9_-]{1,128}',rid))))
  mins=data.get('remainTime')
  rem='%d시간 %02d분'%divmod(int(mins),60) if str(mins).isdigit() else ''
  return visits,rem
 def reserve(self,v):
  return self.call('/api/parking/visit/reservation',{'carNoInformation':v['car'],'visitDate':v['date'].replace('-',''),'visitPhoneNo':v['phone']},method='POST')
 def cancel(self,rid):
  if not re.fullmatch('[a-zA-Z0-9_-]{1,128}',rid):raise Issue('예약번호 오류')
  return self.call('/api/parking/visit/reservation/'+rid,method='PUT')
 def favorites(self):
  data=self.call('/api/parking/v2/favorites',{})
  if not isinstance(data,list):raise Issue('즐겨찾기 형식 미확인')
  return [dict(name=i.get('visitorName') or i.get('name') or '',car=i.get('carNoInformation') or i.get('carNo') or i.get('carNumber') or '',phone=i.get('visitPhoneNo') or i.get('phoneNumber') or i.get('mobileNo') or i.get('phone') or '') for i in data if isinstance(i,dict)]

