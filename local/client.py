"""Opt-in account access. No redirects, credential logging or automatic login retries."""
import datetime as dt, email.utils, json, os, random, re, threading, time, urllib.error, urllib.request, uuid
from pathlib import Path
class Issue(Exception):pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kw):return None
def fields(row,names):
 if not isinstance(row,dict):return {}
 return {k:row[k] for k in names.split() if isinstance(row.get(k),(str,int,float,bool))}

def records(rows,names):
 return [fields(r,names) for r in rows if isinstance(r,dict)] if isinstance(rows,list) else []

def parse_retry_after(value,now_ts=None):
 if not value:return 0.0
 raw=str(value).strip()
 if not raw:return 0.0
 if re.fullmatch(r'[0-9]{1,8}',raw):return float(int(raw))
 try:
  parsed=email.utils.parsedate_to_datetime(raw)
  if parsed is None:return 0.0
  if parsed.tzinfo is None:parsed=parsed.replace(tzinfo=dt.timezone.utc)
  base=time.time() if now_ts is None else now_ts
  return max(0.0,parsed.timestamp()-base)
 except (TypeError,ValueError,OverflowError):return 0.0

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

def _write_secure(target,payload):
 temp=target.with_suffix('.tmp')
 fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
 with os.fdopen(fd,'w') as f:
  os.fchmod(f.fileno(),0o600)
  json.dump(payload,f);f.flush();os.fsync(f.fileno())
 temp.replace(target)

class Client:
 BASE_GAP=5.0
 JITTER_RANGE=(0.5,3.0)
 BACKOFF_STEPS=(3600,7200,14400,21600)
 CIRCUIT_STEPS={3:3600,4:7200,5:21600}
 def __init__(self,root,on_event=None):
  self.file=root/'account.json'
  self.login_data=json.loads(self.file.read_text()) if self.file.exists() else {}
  self.last=0
  self.cool=0.0;self.cool_reason='';self.consecutive_failures=0;self.rate_limit_streak=0;self.blocked_403=False
  self.policy={};self.on_event=on_event
  self.guard_file=root/'guard.json'
  self._load_guard()
  self.session=root/'session.json'
  self.device=root/'device.json';self.adid=''
  try:self.adid=str(json.loads(self.device.read_text()).get('adid') or '')
  except Exception:pass
  if not self.adid:
   self.adid=str(uuid.uuid4())
   try:_write_secure(self.device,{'adid':self.adid})
   except OSError:pass
  self.key=''
  if self.login_data and self.session.exists():
   try:
    saved=json.loads(self.session.read_text())
    if saved.get('id')==self.login_data.get('id') and isinstance(saved.get('key'),str):
     self.key=saved['key']
   except (OSError,ValueError,AttributeError):pass
 def _load_guard(self):
  if not self.guard_file.exists():return
  try:
   g=json.loads(self.guard_file.read_text())
   if isinstance(g,dict):
    self.cool=max(0.0,float(g.get('cool',0.0) or 0.0))
    self.cool_reason=str(g.get('cool_reason') or '')[:100]
    self.consecutive_failures=max(0,int(g.get('consecutive_failures',0) or 0))
    self.rate_limit_streak=max(0,int(g.get('rate_limit_streak',0) or 0))
    self.blocked_403=bool(g.get('blocked_403',False))
  except (OSError,ValueError,TypeError):pass
 def save_guard(self):
  try:
   _write_secure(self.guard_file,dict(
    cool=round(self.cool,3),
    cool_reason=self.cool_reason[:100],
    consecutive_failures=self.consecutive_failures,
    rate_limit_streak=self.rate_limit_streak,
    blocked_403=self.blocked_403,
   ))
  except OSError:pass
 def _emit(self,kind,title,message,cool_until=0,pause_auto=False):
  cb=self.on_event
  if callable(cb):
   try:cb(kind,title,message,cool_until,pause_auto)
   except Exception:pass
 def _pace(self):
  if self.last>0:
   gap=self.BASE_GAP+random.uniform(*self.JITTER_RANGE)
   time.sleep(max(0.0,self.last+gap-time.monotonic()))
  self.last=time.monotonic()
 def _record_success(self):
  if self.consecutive_failures or self.rate_limit_streak or (self.cool_reason and time.time()>=self.cool):
   self.consecutive_failures=0;self.rate_limit_streak=0
   if time.time()>=self.cool:self.cool_reason=''
   self.save_guard()
 def _trigger_rate_limit(self,code,retry_after_header=None):
  self.rate_limit_streak+=1
  base=self.BACKOFF_STEPS[min(self.rate_limit_streak-1,len(self.BACKOFF_STEPS)-1)]
  ra=parse_retry_after(retry_after_header)
  wait_sec=max(base,ra)+random.uniform(0.0,300.0)
  self.cool=max(self.cool,time.time()+wait_sec)
  self.cool_reason=f'HTTP {code} 요청 제한'
  self.save_guard()
  mins=max(1,int(round((self.cool-time.time())/60)))
  self._emit('rate_limit',f'아파트아이 요청 제한({code})',f'요청 제한으로 약 {mins}분간 중단합니다.',self.cool,False)
  return mins
 def _trigger_403(self):
  self.blocked_403=True
  self.cool_reason='HTTP 403 접근 거절'
  self.save_guard()
  self._emit('blocked_403','아파트아이 접근 거절(403)','접근 거절이 감지되어 자동 조회를 중단했습니다. 공식 앱 및 계정 상태를 확인하세요.',0,True)
 def _trigger_401(self):
  self.drop_session()
  self._emit('auth_401','아파트아이 로그인 만료','로그인 세션이 만료되었습니다. 설정에서 재로그인하세요.',0,False)
 def _record_failure(self,reason):
  self.consecutive_failures+=1
  n=self.consecutive_failures
  if n>=3:
   base=self.CIRCUIT_STEPS[min(n,5)]
   wait_sec=base+random.uniform(0.0,300.0)
   self.cool=max(self.cool,time.time()+wait_sec)
   self.cool_reason=f'연속 {n}회 오류'
   self.save_guard()
   mins=max(1,int(round((self.cool-time.time())/60)))
   pause=n>=5
   detail=f'연속 {n}회 오류({reason})로 약 {mins}분간 중단합니다.'+(' 자동 조회도 일시중지했습니다.' if pause else '')
   self._emit('circuit_breaker','아파트아이 연속 오류 중단',detail,self.cool,pause)
   return mins
  self.save_guard()
  self._emit('error','아파트아이 통신 오류',reason,0,False)
  return 0
 def drop_session(self):
  self.key='';self.session.unlink(missing_ok=True)
 def remember_session(self):
  if not self.login_data or not self.key:return
  _write_secure(self.session,{'id':self.login_data['id'],'key':self.key})
 def clear(self):
  self.drop_session();self.login_data={};self.file.unlink(missing_ok=True)
 def call(self,path,body=None,method=None,diagnostic=None):
  if time.time()<self.cool:
   mins=max(1,int(round((self.cool-time.time())/60)))
   raise Issue(f'요청 제한 중 · 약 {mins}분 뒤 확인하세요')
  if self.blocked_403 and path!='/api/v2/login/phone':
   raise Issue('접근 거절(403) 중단 중 · 확인 후 수동 재로그인 필요')
  self._pace()
  parking=path.startswith('/api/parking/')
  headers={'Accept':'application/json','User-Agent':'Dart/3.9 (dart:io)','app-version':'3.3.62','adid':self.adid}
  if body is not None:headers['Content-Type']='application/json; charset=utf-8'
  if not parking:headers.update({'adid-idfa':self.adid,'push-token':'','finger-push-token':''})
  if self.key:headers['mbl-token']=self.key
  host='https://api-car.apti.co.kr' if parking else 'https://api-main.apti.co.kr'
  if parking and not self.key:raise Issue("아파트아이 재로그인이 필요합니다")
  req=urllib.request.Request(host+path,method=method,data=None if body is None else json.dumps(body).encode(),headers=headers)
  try:
   with urllib.request.build_opener(NoRedirect()).open(req,timeout=18) as res:
    raw=res.read(2000000);data=json.loads(raw) if raw else {}
  except urllib.error.HTTPError as e:
   err_raw=e.read(65536)
   if diagnostic is not None:
    diagnostic['http']=e.code
    try:
     data=json.loads(err_raw)
     if isinstance(data,dict):
      for k in ('code','errorCode','status'):
       v=str(data.get(k,''))
       if re.fullmatch(r'[0-9]{3,8}',v):diagnostic[k]=v
      msg=' '.join(str(data.get(k,'')) for k in ('message','displayMessage','error'))
      diagnostic['reason']=[k for k in ('고지','관리비','조회','기간','회원','가입','세대','월','주소','전자고지서','권한','없','제한','인증') if k in msg]
    except Exception:pass
   if e.code==401:
    self._trigger_401();raise Issue('인증 만료 · 재로그인을 확인하세요')
   if e.code==403:
    self._trigger_403();raise Issue('접근 거절(403) · 자동 조회 중단 (공식 앱 확인 필요)')
   if e.code in (429,503):
    ra=e.headers.get('Retry-After') if getattr(e,'headers',None) else None
    mins=self._trigger_rate_limit(e.code,ra)
    raise Issue(f'서비스 요청 제한({e.code}) · 약 {mins}분 중단')
   if e.code in (400,404):
    raise Issue('조회 중단 · HTTP '+str(e.code))
   mins=self._record_failure('HTTP '+str(e.code))
   if mins:raise Issue(f'연속 오류(HTTP {e.code}) · 약 {mins}분 중단')
   raise Issue('조회 중단 · HTTP '+str(e.code))
  except Exception:
   mins=self._record_failure('서버 연결 또는 응답 형식 오류')
   if mins:raise Issue(f'연속 연결 오류 · 약 {mins}분 중단')
   raise Issue('서버 연결 또는 응답 형식을 확인하세요')
  if isinstance(data,dict):
   codes={str(data.get(k)) for k in ('status','code') if data.get(k) is not None}
   if '403' in codes:
    self._trigger_403();raise Issue('접근 거절(403) · 자동 조회 중단 (공식 앱 확인 필요)')
   if any(c in ('401','90001','90002','90005') for c in codes) or ('로그인' in str(data.get('message')) and any(t in str(data.get('message')) for t in ('만료','필요'))):
    self._trigger_401();raise Issue('인증 만료 · 재로그인을 확인하세요')
   if data.get("success") is False:
    mins=self._record_failure('서버 처리 실패')
    if mins:raise Issue(f'연속 처리 실패 · 약 {mins}분 중단')
    raise Issue("서버에서 요청을 처리하지 못했습니다")
  self._record_success()
  return data
 def login(self,x):
  saved=self.login_data
  phone=x.get('id') or saved.get('id','')
  password=x.get('pw') or saved.get('pw','')
  if not re.fullmatch('010[0-9]{8}',phone) or not password:raise Issue('아파트아이 휴대폰 계정을 먼저 설정하세요')
  self.drop_session()
  res=self.call('/api/v2/login/phone',dict(id=phone,password=password,plainText=password))
  if not isinstance(res,dict) or not res.get('mblToken'):raise Issue('로그인 실패 · 아파트아이 계정 또는 인증 방식을 확인하세요')
  self.key=res['mblToken']
  self.blocked_403=False;self.consecutive_failures=0;self.rate_limit_streak=0;self.cool_reason=''
  self.save_guard()
  if x.get('id'):
   if x.get('remember'):
    self.login_data=dict(id=phone,pw=password)
    _write_secure(self.file,self.login_data)
   else:self.login_data={};self.file.unlink(missing_ok=True)
  self.remember_session()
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

 def check_saved_token(self):
  """Run one read-only provider token check; never re-login or delete the saved session."""
  if not self.key:return {'result':'no_token'}
  if time.time()<self.cool:return {'result':'rate_limited'}
  if self.blocked_403:return {'result':'blocked_403'}
  self._pace()
  headers={'Accept':'application/json','Content-Type':'application/json; charset=utf-8','User-Agent':'Dart/3.9 (dart:io)','app-version':'3.3.62','adid':self.adid,'adid-idfa':self.adid,'push-token':'','finger-push-token':'','mbl-token':self.key}
  req=urllib.request.Request('https://api-main.apti.co.kr/api/v2/user/check-token',method='POST',headers=headers)
  try:
   with urllib.request.build_opener(NoRedirect()).open(req,timeout=18) as res:
    result={'http':res.status,'result':'unknown'}
    raw=res.read(2000000)
    try:data=json.loads(raw) if raw else {}
    except (ValueError,UnicodeError):return result
  except urllib.error.HTTPError as e:
   if e.code==403:
    self._trigger_403();return {'http':403,'result':'blocked_403'}
   if e.code in (429,503):
    ra=e.headers.get('Retry-After') if getattr(e,'headers',None) else None
    self._trigger_rate_limit(e.code,ra);return {'http':e.code,'result':'rate_limited'}
   if e.code==401:
    self._emit('auth_401','아파트아이 로그인 만료','저장된 토큰 확인 결과 만료되었습니다.',0,False)
    return {'http':401,'result':'rejected'}
   self._record_failure('HTTP '+str(e.code))
   return {'http':e.code,'result':'unknown'}
  except (OSError,ValueError):
   self._record_failure('토큰 검사 연결 오류')
   return {'result':'unknown'}
  if isinstance(data,dict):
   codes={k:str(data[k]) for k in ('status','code','errorCode') if k in data and re.fullmatch('[0-9]{1,8}',str(data[k]))}
   flags={k:data[k] for k in ('valid','isValid','success') if type(data.get(k)) is bool}
   result.update(codes=codes,flags=flags)
   if '403' in codes.values():
    self._trigger_403();result['result']='blocked_403'
   elif any(v in ('401','90001','90002','90005') for v in codes.values()) or flags.get('valid') is False or flags.get('isValid') is False:
    result['result']='rejected'
   elif flags.get('success') is False:result['result']='unknown'
   elif flags.get('valid') is True or flags.get('isValid') is True:
    self._record_success();result['result']='valid'
   elif flags.get('success') is True:
    self._record_success();result['result']='accepted'
   elif data:
    self._record_success();result['result']='response'
  return result

 def verify(self):
  res=self.call('/api/v2/user/check-token',method='POST')
  if not isinstance(res,dict) or res.get('valid') is False or res.get('isValid') is False:
   self._trigger_401();raise Issue('로그인 확인 실패 · 재로그인 필요')
  return '세션 확인 요청 정상 응답' if res else '빈 응답 · 유효성 미확인'

 def collect(self,mode):
  errors=[]
  def get(label,path,method='GET',want=list):
   try:
    result=self.call(path,method=method)
    if isinstance(result,want) and (want==list or result):return result
   except Issue:
    if not self.key or self.cool>time.time() or self.blocked_403:raise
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
