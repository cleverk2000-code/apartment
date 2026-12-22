"""Opt-in account access. No redirects, credential logging or automatic login retries."""
import json, time, urllib.request, urllib.error, threading, os, re
from pathlib import Path
class Issue(Exception):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kw):return None
def fields(row,names):
 if not isinstance(row,dict):return {}
 return {k:row[k] for k in names.split() if isinstance(row.get(k),(str,int,float,bool))}

def records(rows,names):
 return [fields(r,names) for r in rows if isinstance(r,dict)] if isinstance(rows,list) else []

def fee_info(h,d):
 meta=fields(h,'bfMonthFee bfDueFee autoTransferYN area')
 meta.update(fields(d,'paymentCompleted'))
 info=records(h.get('paymentInformation'),'endDate')
 meta['due']=info[0].get('endDate') if info else None
 meta['energy']=fields(h.get('energyCondition'),'myFee avgFee compAvg')
 discount=d.get('discount') or {}
 meta.update(fields(discount,'discountFee'))
 meta['discounts']=[]
 for k in ['maintenance','energy']:
  for row in discount.get(k) or []:
   if isinstance(row,dict):
    meta['discounts'].append(dict(fields(row,'title amt'),parts=records(row.get('data'),'title amt')))
 meta['usage']=[dict(fields(r,'itemName usage unit increase fee itemNo'),parts=records(r.get('list'),'title itemName name usage unit fee amt')) for r in d['detail'] if isinstance(r,dict)]
 return meta

def parking_info(data):
 info=fields(data,'parkedTime remainTime expectedParkingFee basedMinutes basedMinutesFare serviceYn isReservation isReservable')
 info.update(fields(data.get('exceptions'),'exHolidayUseYn exSatUseYn exSunUseYn'))
 return info

class Client:
 def __init__(self,root):
  self.file=root/'account.json'
  self.login_data=json.loads(self.file.read_text()) if self.file.exists() else {}
  self.last=0
  self.cool=0;self.policy={}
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
  if isinstance(data,dict) and (any(str(data.get(k)) in ('401','403','90001','90002','90005') for k in ('status','code')) or ('로그인' in str(data.get('message')) and any(t in str(data.get('message')) for t in ('만료','필요')))):
   self.key='';raise Issue('인증 또는 조회 실패 · 계정을 확인하세요')
  if isinstance(data,dict) and data.get("success") is False:raise Issue("서버에서 요청을 처리하지 못했습니다")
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
  return dict(month=m,total=h['monthFee'],items=items,meta=fee_info(h,d))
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
   detail=fields(row,'carInDate carOutDate parkedTimeLong parkedTime discountTime calcTime')
   for field,aliases in [('carInDate',('entryAt','inDate','carEntryDate')),('carOutDate',('exitAt','outDate','carExitDate'))]:
    if not detail.get(field):detail[field]=next((str(row[a]) for a in aliases if row.get(a)),None)
   used=used or bool(detail.get('carInDate') or detail.get('carOutDate'))
   visits.append(dict(car=car,date=date,kind=kind,id=rid,detail=detail,canCancel=bool(not used and re.fullmatch('[a-zA-Z0-9_-]{1,128}',rid))))
  self.policy=parking_info(data)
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

 def verify(self):
  res=self.call('/api/v2/user/check-token',method='POST')
  if not isinstance(res,dict) or res.get('valid') is False or res.get('isValid') is False:
   self.key='';raise Issue('로그인 확인 실패 · 재로그인 필요')
  return '세션 확인 요청 정상 응답' if res else '빈 응답 · 유효성 미확인'

 def collect(self,mode):
  errors=[]
  def get(label,path,method='GET',want=list):
   try:
    result=self.call(path,method=method)
    if isinstance(result,want) and (want==list or result):return result
   except Issue:
    if not self.key or self.cool>time.time():raise
   errors.append(label)
   return None
  out={}
  if mode=='profile':
   account={}
   for path,method in [('/api/v2/user/information','POST'),('/v3/api/users/information','GET'),('/v3/api/users/information/detail','GET')]:
    raw=get('계정 '+path.split('/')[2]+(' 상세' if path.endswith('detail') else ''),path,method,dict)
    if not raw:continue
    for part in [raw,raw.get('user'),raw.get('apartment'),raw.get('aptInfo')]:
     account.update(fields(part,'userId code electronicBill aptName aptNm apartmentName complexName danjiName dong ho area userName name aptCode'))
   if account:
    for k in ('userId','name','userName','ho'):
     if k in account:
      v=str(account[k]);account[k]=v[:1]+'***'+(v[-1:] if len(v)>2 else '')
    out['profile']=account
  elif mode=='payments':
   for code in ('001','002','003','004','005'):
    rows=get('납부 '+code,'/v3/api/management-fee/payment/'+code)
    if rows is not None:out['pay'+code]=records(rows,'billYm payDate amt stateName')
   for key,suffix,keys in [('next','payment-next','myCash couponCnt nextBillYm'),('discount','auto-discount','honeyYn schBillYm'),('energy','energy','')]:
    raw=get(suffix,'/api/v2/manage/'+suffix,want=dict)
    if not raw:continue
    if key=='energy':
     energy=raw.get('energy')
     if not isinstance(energy,dict):errors.append('에너지 상세');continue
     out[key]={k:fields(energy.get(k),'fee use unit') for k in ('electric','water','heat','hotwater')}
    else:out[key]=fields(raw,keys)
  elif mode=='service':
   data=get('주차 신청','/api/parking/v2/application/status','POST',dict)
   if data:out['service']=fields(data,'isInOperationApt isApplied')
  return out,errors
