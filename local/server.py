import calendar, datetime as dt, json, os, random, re, threading, time, secrets, tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from history_probe import run as run_history_probe
from range_probe import range_run
from report_sync import run as run_report_sync, fill_cache, parking_snapshot, map_fields, merge_summary
from manual import SCHEMA, apply as apply_manual
from records import GROUPS, SOURCES, apply_records
import billing_notice as monthly
import parking_notice
import alert_notice
DEFAULT=["개인정보 수집 및 이용 동의","개인정보 제3자 제공 동의"]
root=Path(os.getenv("APPDATA","/data"))
root.mkdir(exist_ok=True)
path=root/"state.json"
os.umask(0o077)
lock=threading.RLock()
gate=threading.Lock()
token=secrets.token_urlsafe()
tz=dt.timezone(dt.timedelta(hours=9))
def now():return dt.datetime.now(tz)
def today():return now().date()
def next_due(hours):
 base=hours*3600
 span=max(180,min(1200,int(base*0.1)))
 return time.time()+base+random.uniform(-span,span)
def initial():
 return dict(fees={},favorites={},rules={},queue={},manual_reports={},parking_months={},refresh_settings={"billing":0,"parking":0},parking_lookup_paused=True,manual_visits={},combined_records={},combined_receipts={},public_energy_benchmarks={},terms=[DEFAULT],pending=None,status="계정을 연결하면 예약과 취소를 실행할 수 있습니다",remaining="",last="",auto=False,updated="",delay=90,provider_paused=True)
db=initial()
if path.exists():db.update(json.loads(path.read_text()))
BILL_TARGETS=monthly.targets_from_file()
monthly.init_settings(db,BILL_TARGETS,now())
def save():
 with lock:
  with tempfile.NamedTemporaryFile(dir=root,delete=False,mode='w') as f:
   json.dump(db,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
  os.replace(f.name,path)
def network_ready():return bool(client.key) and not db.get('provider_paused',True) and not getattr(client,'blocked_403',False)
def guard_summary():
 cool=float(getattr(client,'cool',0) or 0)
 return dict(cool_until=int(cool) if cool>time.time() else 0,reason=str(getattr(client,'cool_reason','') or ''),failures=int(getattr(client,'consecutive_failures',0) or 0),blocked_403=bool(getattr(client,'blocked_403',False)))
def state():
 with lock:return dict(db,manual_schema=SCHEMA,combined_schema=GROUPS,combined_sources=SOURCES,billing_targets=BILL_TARGETS,billing_entity=monthly.ENTITY,guard=guard_summary(),busy=gate.locked(),connected=network_ready(),stored=bool(client.login_data),months=months(),csv=csvdata(),today=str(today()),token=token)
def check(ok,msg="입력 내용을 확인해 주세요"):
 if not ok:raise ValueError(msg)
def vehicle(v):
 car=re.sub(r'\s','',v["car"]); phone=re.sub(r'[- ]','',v["phone"])
 check(re.fullmatch('[0-9]{2,3}[가-힣][0-9]{4}',car) and re.fullmatch('010[0-9]{8}',phone),"차량번호와 010 휴대폰 번호를 확인해 주세요")
 return dict(car=car,phone=phone,name=v.get('name','').strip()[:25] or car)
def dates(a,b,days):
 a=dt.date.fromisoformat(a);b=dt.date.fromisoformat(b)
 check(today()<=a<=b and (b-a).days<=365 and days and set(days)<=set(range(7)),"오늘부터 최대 366일 범위와 요일을 선택하세요")
 return [str(d) for i in range((b-a).days+1) if (d:=a+dt.timedelta(days=i)).isoweekday()%7 in days]
def add(v,ds,source):
 n=0
 for d in ds:
  k=v['car']+'@'+d
  if k not in db['queue']:
   db['queue'][k]=dict(v,date=d,status='대기',source=source,reason="");n+=1
 return n
def next_month_bounds(day):
 start=(day.replace(day=calendar.monthrange(day.year,day.month)[1])+dt.timedelta(days=1))
 return start,start.replace(day=calendar.monthrange(start.year,start.month)[1])
def monthrun(day, immediate=False, selected=None):
 ready=[];generated=0;matched=0
 if immediate:
  start=day;end=day.replace(day=calendar.monthrange(day.year,day.month)[1]);m=str(day)[:7]
 else:
  if day.day!=calendar.monthrange(day.year,day.month)[1]:return
  start,end=next_month_bounds(day);m=str(start)[:7]
  if m in db.get('parking_month_runs',{}):return
  jit=db.get('parking_month_jitter')
  if not isinstance(jit,dict) or jit.get('month')!=m or not isinstance(jit.get('minute'),int) or not (0<=jit['minute']<=30):
   jit=dict(month=m,minute=random.randint(0,30))
   db['parking_month_jitter']=jit;save()
  if now().strftime('%H:%M')<f"12:{jit['minute']:02d}":return
 for key,rule in db['rules'].items():
  if selected is not None and key not in selected:continue
  if not rule.get('enabled'):continue
  matched+=1
  ds=dates(str(start),str(end),rule['days'])
  generated+=add(vehicle(rule),ds,'매월')
  if not immediate:rule['last']=m
  if rule.get('execute'):
   ready.extend(dict(vehicle(rule),date=d) for d in ds if db['queue'][rule['car']+'@'+d]['status']=='대기' and db['queue'][rule['car']+'@'+d]['source']=='매월')
 if not matched:
  if immediate:message('사용 중인 규칙이 없습니다')
  return
 ready=sorted({(r['car'],r['date']):r for r in ready}.values(),key=lambda r:(r['date'],r['car']))
 if not immediate:
  # Record before any network action. Never resume a partial or refused batch automatically.
  db.setdefault('parking_month_runs',{})[m]=dict(status='준비',count=len(ready),created=now().isoformat())
 save()
 if ready:
  if len(ready)>31:
   if not immediate:db['parking_month_runs'][m]['status']='수동 확인 필요'
   message('월간 예약 31건 초과 · 대기 목록에서 확인하세요');return
  if network_ready() and DEFAULT in db['terms'] and not gate.locked() and time.time()>=client.cool:
   launch_batch('book',ready,parking_month=m if not immediate else None)
  else:
   if not immediate:db['parking_month_runs'][m]['status']='로그인 또는 동의 필요'
   message('매월 일정 대기 · 로그인, 동의 또는 요청 제한 상태 확인 필요')
 elif immediate:
  message(f'지금 시행 · 규칙 {matched}개 · 신규 대기 {generated}건 · 추가 전송 대상 없음')
 else:
  db['parking_month_runs'][m]['status']='대기 또는 기존 예약만 있음';save()
def auto_refresh():
 if db.get("parking_lookup_paused",True):return
 if not network_ready() or gate.locked() or time.time()<client.cool:return
 for key,action in [('parking','parking')]:
  hours=db.get('refresh_settings',{}).get(key,0)
  m=str(today())[:7]
  if hours and time.time()>=db.get('refresh_due',{}).get(key,float('inf')):
   db.setdefault('refresh_due',{})[key]=next_due(hours);save()
   try:act(dict(action=action,**({'month':m} if key=='parking' else {})))
   except ValueError:pass
   break
def monthly_bill_tick():
 clock=now()
 if not monthly.schedule_due(db,clock) or not network_ready() or gate.locked() or time.time()<client.cool:return
 if time.time()<max(db.get('aftersync',0),db.get('afterhistory',0),db.get('afterreport-sync',0)):return
 if not gate.acquire(False):return
 cfg=db['monthly_billing']
 cfg.update(attempted=clock.date().isoformat(),last_checked=clock.strftime('%Y-%m-%d %H:%M KST'),status='새 고지서 확인 중')
 save();halt.clear()
 def work():
  try:
   monthly.update(client,db,lock,save,clock,halt)
  except Issue as e:
   with lock:
    db['monthly_billing']['status']=str(e);save()
   emit_if_unreported('아파트아이 관리비 조회 오류',str(e))
  except Exception:
   with lock:
    db['monthly_billing']['status']='서버 응답 확인 실패';save()
   emit_if_unreported('아파트아이 관리비 조회 오류','서버 응답 확인 실패')
  finally:gate.release()
 threading.Thread(target=work,daemon=True).start()
def bill(x):
 m=x['month']; check(dt.datetime.strptime(m,'%Y-%m').strftime('%Y-%m')==m and m<=str(today())[:7])
 def val(v):
  n=int(str(v).replace(',','')); check(abs(n)<1000000000);return n
 check(all(re.fullmatch(r'[가-힣a-zA-Z0-9][가-힣a-zA-Z0-9 /()._-]{0,39}',k.strip()) for k in x.get('items',{})),'항목 이름을 확인하세요')
 return m,dict(total=val(x['total']),items={k.strip()[:40]:val(v) for k,v in x.get('items',{}).items() if k.strip()},source='직접 입력')
def message(s):
 with lock:db['status']=s;save()
def months():
 d=today().replace(day=1);ms=[]
 for _ in range(24):
  ms.append(str(d)[:7]);d=(d-dt.timedelta(days=1)).replace(day=1)
 return ms[::-1]
def csvdata():
 import csv,io
 out=io.StringIO();w=csv.writer(out)
 keys=sorted(set(k for b in db['fees'].values() for k in b['items'])) or ['일반관리비','전기료','수도료','난방비','청소비','경비비']
 w.writerow(['월','총액']+keys)
 for m in sorted(set(months())|set(db['fees'])):
  row=db['fees'].get(m,{})
  w.writerow([m,row.get('total','')]+[row.get('items',{}).get(k,'') for k in keys])
 return out.getvalue()
def importrows(content):
 import csv,io
 rows=csv.reader(io.StringIO(content.lstrip('\ufeff')),delimiter='\t' if '\t' in content else ',')
 keys=next(rows,[])
 check(keys[:2]==['월','총액'] and len(set(keys))==len(keys),'첫 두 열을 월,총액으로 지정하세요')
 result=[]
 for r in rows:
  if not any(r):continue
  check(len(r)==len(keys),'열 수 또는 쉼표를 확인하세요')
  if not any(r[1:]):continue
  result.append(dict(month=r[0].strip(),total=r[1],items={k:v for k,v in zip(keys[2:],r[2:]) if v.strip()}))
 check(0<len(result)<=120 and len({x['month'] for x in result})==len(result),'빈 자료 또는 중복 월을 확인하세요')
 return [bill(x) for x in result]

from client import Client,Issue
def parse_energy_home(raw,expected=None):
 if not isinstance(raw,dict):return None
 ym=str(raw.get('billYm','')).replace('-','')
 if not re.fullmatch(r'20[0-9]{2}(0[1-9]|1[012])',ym) or (expected and ym!=expected):return None
 energy=raw.get('energyCondition')
 if not isinstance(energy,dict):return None
 def money_fields(obj,keys):
  return {k:v for k in keys if type(v:=obj.get(k)) is int and 0<=v<1000000000} if isinstance(obj,dict) else {}
 categories={}
 data=energy.get('data')
 if isinstance(data,dict):
  for kind,key in (('electricity','electricData'),('water','waterData'),('hot_water','hotWaterData'),('heat','heatingData')):
   v=money_fields(data.get(key),('fee','feeMin','feeMax','feeAvg'))
   if 'feeAvg' in v:categories[kind]=v
 summary=money_fields(energy,('myFee','avgFee'))
 comp=energy.get('compAvg')
 if type(comp) is int and -100<=comp<=10000:summary['compAvg']=comp
 if not categories and not summary:return None
 return ym[:4]+'-'+ym[4:],{'source':'아파트아이 서버','categories':categories,'summary':summary}
class EnergyClient(Client):
 def call(self,*args,**kwargs):
  raw=super().call(*args,**kwargs)
  route=args[0] if args else kwargs.get("path",kwargs.get("route",""))
  match=re.fullmatch(r'/api/v2/manage/home(?:/(20[0-9]{2}(?:0[1-9]|1[012])))?',route if isinstance(route,str) else '')
  if match:
   parsed=parse_energy_home(raw,match.group(1))
   if parsed:
    month,row=parsed
    with lock:
     cache=db.setdefault('energy_server_comparisons',{})
     if cache.get(month)!=row:cache[month]=row;save()
  return raw
_last_client_alert=[0.0]
def handle_client_event(kind,title,msg,cool_until=0,pause_auto=False):
 with lock:
  if pause_auto:db['provider_paused']=True
  _last_client_alert[0]=time.monotonic()
  alert_notice.record(db,kind,title,msg,cooldown_until=cool_until,now_fn=now)
  save()
def emit_if_unreported(title,msg):
 with lock:
  if time.monotonic()-_last_client_alert[0]>3.0:
   alert_notice.record(db,'error',title,msg,now_fn=now)
   save()
client=EnergyClient(root,on_event=handle_client_event)
halt=threading.Event()
def monthid(x):
 m=x.replace('-','')
 check(re.fullmatch(r'20[0-9]{2}(0[1-9]|1[012])',m),'조회 월을 확인하세요')
 return m
def refresh(m):
 visits,rem=client.parking(monthid(m))
 with lock:
  parking_snapshot(db,m,visits,rem,client.policy,now)
  save()
 return visits
def identity(row):
 return (row['car'],row['date'],row['id'])
def eligible(r):
 return r.get('canCancel') is True and r['date']>=str(today()) and r.get('id') and not (r.get('detail',{}).get('carInDate') or r.get('detail',{}).get('carOutDate'))
def prepare(action,x):
 check(network_ready(),'설정에서 아파트아이 계정을 먼저 연결하세요')
 check(x.get('confirmed') is True,'전송할 내역을 확인하세요')
 if action=='cancel':
  ids=x['ids']
  check(isinstance(ids,list) and 0<len(ids)<=31 and all(isinstance(k,str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',k) for k in ids) and len(set(ids))==len(ids),'취소할 예약을 1~31건 선택하세요')
  month=x.get('month')
  if month is not None:check(isinstance(month,str) and re.fullmatch(r'20[0-9]{2}-(0[1-9]|1[012])',month),'조회 월을 확인하세요')
  cached={r['id']:r for m,snap in db.get('parking_months',{}).items() if month is None or m==month for r in snap.get('visits',[]) if eligible(r) and (month is None or r['date'][:7]==month)}
  rows=[cached[k].copy() for k in ids if k in cached]
  check(len(rows)==len(ids) and {r['id'] for r in rows}==set(ids),'목록을 다시 조회하세요')
  check(sorted([list(identity(r)) for r in rows])==sorted(x['snapshot']),'변경된 예약입니다. 다시 확인하세요')
  return rows
 check(DEFAULT in db['terms'],'설정에서 필수 항목 동의 설정을 확인하세요')
 if action=='book':
  ds=dates(x['start'],x['end'],x['days'])
  rows=[dict(vehicle(x),date=d) for d in ds]
 else:
  check(action=='send' and len(set(x['keys']))==len(x['keys']))
  rows=[]
  for k in x['keys']:
   r=db['queue'][k]
   check(r['status']=='대기','대기 상태의 일정만 전송할 수 있습니다')
   rows.append(dict(vehicle(r),date=r['date']))
 check(0<len(rows)<=31,'한 번에 1~31일을 선택하세요')
 check(all(today()<=dt.date.fromisoformat(r['date'])<=today()+dt.timedelta(days=90) for r in rows),'오늘부터 90일 이내로 지정하세요')
 return rows
def batch(action,rows,parking_month=None):
 cancel=action=='cancel'
 ok=skip=0
 current=None
 sent=False
 last_send=None
 try:
  snapshot={}
  for i,r in enumerate(rows):
   if halt.is_set():break
   sent=False;current=None
   k=r['car']+'@'+r['date']
   m=r['date'][:7]
   with lock:
    db['status']=f"{'취소' if cancel else '예약'} {i+1}/{len(rows)} · {r['date']} 확인 중"
    save()
   before=snapshot[m] if m in snapshot else refresh(m)
   snapshot[m]=before
   matches=[x for x in before if x['car']==r['car'] and x['date']==r['date']]
   with lock:
    if cancel:
     selected=[v for v in before if v['id']==r['id']]
     if len(selected)!=1 or not eligible(selected[0]) or identity(selected[0])!=identity(r):raise Issue('예약번호 또는 차량 정보 변경 · 취소 중단')
    elif matches:
     skip+=1
     if k in db['queue']:db['queue'][k].update(status='이미 예약됨',reason='')
     save();continue
    if halt.is_set():break
    if not cancel and db['queue'].get(k,{}).get('status')=='결과 확인 필요':raise Issue('미확정 내역을 먼저 확인하세요')
    current=db['queue'].setdefault(k,dict(r,source='서버' if cancel else '일괄'))
    if not cancel:current.update(r)
    current.update(status='결과 확인 필요',reason='취소' if cancel else '예약')
    save()
   if parking_month is not None and last_send is not None:
    # Space actual submissions by a random 19-35s interval, including verification time.
    if halt.wait(max(0,random.uniform(19,35)-(time.monotonic()-last_send))):
     with lock:current.update(status='대기',reason='');save()
     break
   if parking_month is not None and (not network_ready() or halt.is_set()):
    with lock:current.update(status='대기',reason='');save()
    break
   sent=True
   last_send=time.monotonic()
   if cancel:client.cancel(r['id'])
   else:client.reserve(r)
   after=refresh(m)
   snapshot[m]=after
   if cancel:
    verified=not any(v['id']==r['id'] or (v['car']==r['car'] and v['date']==r['date']) for v in after)
   else:
    verified=any(v['car']==r['car'] and v['date']==r['date'] for v in after)
   if not verified:raise Issue('서버 반영 미확인 · 자동 재시도 중지')
   with lock:
    current.update(status='취소 확인' if cancel else '예약 확인',reason='')
    ok+=1;sent=False;save()
  if parking_month is not None:
   with lock:
    run=db['parking_month_runs'][parking_month]
    run.update(status='완료' if not halt.is_set() and ok+skip==len(rows) else '중단',confirmed=ok,duplicates=skip)
    if not halt.is_set() and ok+skip==len(rows) and len(rows)>0:
     db['parking_notice']={'month':parking_month,'confirmed':ok,'duplicates':skip,'count':len(rows),'complete':True}
    save()
  message(('중지 · ' if halt.is_set() else '')+('취소' if cancel else '예약')+f' 확인 {ok}건 · 중복 {skip}건 · 미처리 {len(rows)-ok-skip}건')
 except Exception as exc:
  if parking_month is not None:
   with lock:db['parking_month_runs'][parking_month].update(status='오류 · 자동 재시도 금지',confirmed=ok,duplicates=skip);save()
  detail=str(exc) if isinstance(exc,Issue) else '통신 또는 응답 형식 확인 필요'
  emit_if_unreported('아파트아이 주차 예약 오류',f'{detail} (완료 {ok}건)')
  message(f'{detail} · 완료 {ok}건 · 중복 {skip}건'+(' · 마지막 요청은 재전송 전에 공식 앱 확인' if sent else ''))
 finally:
  gate.release()
def launch_batch(a,rows,parking_month=None):
 check(gate.acquire(False),'다른 요청 진행 중')
 halt.clear()
 db['status']=f'{len(rows)}건 확인 시작'
 if parking_month is not None:db['parking_month_runs'][parking_month]['status']='진행 중';save()
 threading.Thread(target=batch,args=(a,rows,parking_month),daemon=True).start()

def sync(x):
 try:
  a=x['action']
  if a=='login':
   message("휴대폰 계정 로그인 중");client.login(x)
   with lock:db["provider_paused"]=not bool(client.key);save()
   message("연결됨 · 원하는 항목을 동기화하세요");return
  if not network_ready():raise Issue('설정에서 휴대폰 계정 로그인 또는 재로그인을 진행하세요')
  if a=='token-check':
   message('저장 토큰 유효성 검사 중')
   r=client.check_saved_token()
   labels={'valid':'유효함','rejected':'서버 인증 거부','blocked_403':'접근 거절(403)','accepted':'서버 검사 성공 응답','response':'응답 수신 · 유효성 명시 없음','unknown':'판정 불가','no_token':'저장 토큰 없음','rate_limited':'요청 제한'}
   with lock:
    db['tokenCheck']=dict(r,checked=now().strftime('%Y-%m-%d %H:%M:%S'),label=labels.get(r.get('result'),'판정 불가'));save()
   message('토큰 검사 · '+labels.get(r.get('result'),'판정 불가')+(' (HTTP '+str(r['http'])+')' if 'http' in r else ''));return
  if a=='energy-api-audit':
   # Bounded user-requested read-only fetch; June tests historical support.
   results={}
   def fetch(route,expected=None):
    if halt.is_set() or not client.key or time.time()<client.cool:return {'outcome':'stopped'}
    if results and halt.wait(random.uniform(12,18)):return {'outcome':'stopped'}
    if halt.is_set() or time.time()<client.cool:return {'outcome':'stopped'}
    diagnostic={}
    try:
     raw=client.call(route,diagnostic=diagnostic)
     parsed=parse_energy_home(raw,expected)
     if not parsed:return {'outcome':'month_mismatch_or_unavailable'}
     m,row=parsed
     return {'outcome':'ok','month':m,'categories':sorted(row['categories']),'summary':sorted(row['summary'])}
    except Issue:
     code=diagnostic.get('http') or diagnostic.get('status')
     return {'outcome':'error','http':code if type(code) is int else None}
    except Exception:return {'outcome':'error'}
   def step(route,expected=None):
    r=fetch(route,expected);results[route]=r
    with lock:db['energyApiAudit']=dict(results);save()
    return r
   if x.get('latest_only') is True:
    step('/api/v2/manage/home');return
   june=step('/api/v2/manage/home/202606','202606')
   if june['outcome']=='ok' and june.get('categories'):
    current=step('/api/v2/manage/home')
    if current['outcome']!='ok':return
    for ym in ('202605','202607','202608','202609','202610','202611'):
     if current.get('month')==ym[:4]+'-'+ym[4:]:continue
     r=step('/api/v2/manage/home/'+ym,ym)
     if r['outcome']!='ok':break
   elif june['outcome']=='month_mismatch_or_unavailable' or june.get('http') in (400,404):
    step('/api/v2/manage/home')
   return
  if a=='report-sync':
   message('상세 기록 서버 조회 중')
   run_report_sync(client,db,lock,save,now,today,halt)
   message('서버에서 확인된 상세 기록 갱신 완료');return
  if a=='october-check':
   message('2026년 10월 고지서 확인 중')
   diagnostic={}
   try:
    data=client.call('/v3/api/management-fee/history/202610',diagnostic=diagnostic)
    from history_probe import detail_data, money
    detail=detail_data(data)
    total=money(data.get('monthFee')) if isinstance(data,dict) else None
    report=dict(outcome='ok',month=detail['month'],itemCount=detail['itemCount'],amountItems=len(detail['items']),total=total is not None,verified=detail['month']=='2026-10')
    with lock:
     if report['verified'] and total is not None and total>=0 and '2026-10' not in db['fees']:
      db['fees']['2026-10']=dict(total=total,items=detail['items'],source='아파트아이')
      db['updated']=now().strftime('%m.%d %H:%M')
     db['octoberCheck']=report
    message('2026년 10월 고지서 확인 완료');return
   except Issue:
    with lock:db['octoberCheck']=dict(outcome='error',**diagnostic);save()
    raise
  if a=='range-probe':
   message('관리비 조회 가능 기간 확인 중')
   range_run(client,db,lock,save,today,halt)
   message('관리비 조회 가능 기간 확인 완료');return
  if a=='history-probe':
   message('과거 관리비 조회 범위 확인 중')
   run_history_probe(client,db,lock,save,today,halt)
   message('과거 관리비 조회 범위 확인 완료');return
  if a=='summary-test':
   message('최근 고지서 요약 조회 중')
   h=client.call('/api/v2/manage/home')
   keys='billYm monthFee bfMonthFee bfDueFee autoTransferYN area paymentInformation energyCondition detail discount paymentCompleted feeList mgmtFee maintenanceFeeInfoResDtoList data result body'.split()
   report=dict(shape=type(h).__name__,fields=[],present=[],month='',total=False,due=False,energy=[])
   if isinstance(h,dict):
    report['fields']=[k for k in keys if k in h]
    report['present']=[k for k in report['fields'] if h[k] not in (None,'',[],{})]
    ym=str(h.get('billYm','')).replace('-','')
    if re.fullmatch(r'20[0-9]{2}(0[1-9]|1[0-2])',ym):report['month']=ym
    report['total']=bool(re.fullmatch(r'-?[0-9]{1,12}',str(h.get('monthFee','')).replace(',','')))
    report['due']=any(isinstance(v,dict) and bool(v.get('endDate')) for v in h['paymentInformation']) if isinstance(h.get('paymentInformation'),list) else False
    report['energy']=[k for k in ('myFee','avgFee','compAvg') if isinstance(h.get('energyCondition'),dict) and h['energyCondition'].get(k) is not None]
    if report['month'] and report['total']:
     try:
      month=ym[:4]+'-'+ym[4:]
      m,b=bill(dict(month=month,total=h['monthFee'],items={}))
      b['source']='아파트아이'
      with lock:
       if m not in db['fees']:db['fees'][m]=b;db['updated']=now().strftime('%m.%d %H:%M')
     except (ValueError,TypeError):pass
   with lock:db['summaryCheck']=report
   message('관리비 요약 확인 완료 · '+(report['month'] or '고지월 미확인'));return
  if a=='parking':
   m=x.get('month') or str(today())[:7]
   visits=refresh(m)
   message(f'{m} 방문 내역 {len(visits)}건 갱신');return
  if a=='parking-policy':
   raw=client.call('/api/parking/v2/application/status',method='POST')
   with lock:
    merge_summary(db,str(today())[:7],'parking',map_fields('parking',raw,{'operation':'isInOperationApt','applied':'isApplied'}),now().strftime('%Y-%m-%d %H:%M KST'));save()
   message('주차 운영 상태 확인 완료');return
  if a=='favorites-refresh':
   favs=client.favorites();n=0
   with lock:
    for r in favs:
     try:v=vehicle(r)
     except (ValueError,TypeError,AttributeError):continue
     db['favorites'].setdefault(v['car'],v);n+=1
   message(f'즐겨찾기 {n}/{len(favs)}건 확인');return
  n=0;missing=0
  for m in months()[::-1][:24 if a=='history' else 2]:
   if db['fees'].get(m,{}).get('source')=='직접 입력' or (a=='history' and m in db['fees']):continue
   message(m+' 관리비 조회 중')
   try:row=client.fees(m)
   except Issue as e:
    if str(e).startswith(m) and missing<1:missing+=1;continue
    raise
   m,b=bill(row);b['source']='아파트아이'
   with lock:db['fees'][m]=b;db['updated']=now().strftime('%m.%d %H:%M');save()
   n+=1;missing=0
  message(f'관리비 {n}개월 갱신 · 기존 수기 내역 유지')
 except Issue as e:message(str(e))
 except Exception:message('응답 형식 불일치 · 조회 중단')
 finally:gate.release()


def mark(k):
 row=db["queue"][k]
 check(row["status"]=="대기")
 row["status"]="직접 예약 확인"
 db["status"]="직접 처리한 예약으로 기록했습니다"
def act(x):
 a=x['action']
 with lock:
  if a=='stop':
   halt.set();return
  if a=='parking-lookup-pause':
   check(type(x.get('paused')) is bool,'조회 중단 여부를 확인하세요')
   paused=x['paused']
   was_paused=db.get('parking_lookup_paused',True)
   db['parking_lookup_paused']=paused
   if was_paused and not paused:
    hours=db.get('refresh_settings',{}).get('parking',0)
    if hours:db.setdefault('refresh_due',{})['parking']=next_due(hours)
   db['status']='방문주차 독립 조회 중단 · 예약 결과 확인 유지' if paused else '방문주차 조회 재개 · 정기 조회는 설정 시간 후 실행'
   save();return
  if a in ('parking','parking-policy','favorites-refresh'):
   check(not db.get('parking_lookup_paused',True),'방문주차 조회 중단 중 · 조회 재개 버튼을 사용하세요')
  check(not gate.locked(),'동기화가 진행 중입니다')
  if a=='energy-comparison-import':
   import math
   incoming=x.get('months')
   check(isinstance(incoming,dict) and 1<=len(incoming)<=24,'비교 자료 월을 확인하세요')
   staged={}
   for m,entry in incoming.items():
    check(re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',m) and m<=str(today())[:7])
    check(isinstance(entry,dict) and set(entry)=={'source','electricity_average_delta_pct','usage'} and entry['source']=='공식 고지서')
    pct=entry['electricity_average_delta_pct'];check(type(pct) in (int,float) and math.isfinite(pct) and -100<pct<=5000)
    u=entry['usage'];check(isinstance(u,dict) and 'electricity' in u and set(u)<={'electricity','water','hot_water','heat','filtered_water'})
    for k,v in u.items():
     check(isinstance(v,dict) and set(v)=={'current','previous_year','previous_month'})
     check(all(type(n) in (int,float) and math.isfinite(n) and 0<=n<=1000000 for n in v.values()))
     existing=db.get('manual_reports',{}).get(m,{}).get('energy',{}).get(k)
     check(existing is None or existing==v['current'],'기존 실제 사용량과 비교 자료 불일치')
    staged[m]=entry
   db.setdefault('energy_comparisons',{}).update(staged)
   save();return
  if a=='public-energy-import':
   import math
   incoming=x.get('months')
   check(isinstance(incoming,dict) and 1<=len(incoming)<=24,'공개 비교 자료 월을 확인하세요')
   staged={}
   for m,entry in incoming.items():
    check(re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',m) and m<=str(today())[:7])
    check(isinstance(entry,dict) and set(entry)<={'source','basis','categories','summary'} and isinstance(entry.get('source'),str) and 0<len(entry['source'].strip())<=60)
    cats=entry.get('categories')
    check(isinstance(cats,dict) and bool(cats) and set(cats)<={'electricity','water','hot_water','heat'})
    clean_cats={}
    for k,v in cats.items():
     check(isinstance(v,dict) and bool(v) and set(v)<={'feeAvg','usageAvg'})
     cv={}
     if 'feeAvg' in v:
      n=v['feeAvg'];check(type(n) is int and 0<=n<1000000000);cv['feeAvg']=n
     if 'usageAvg' in v:
      n=v['usageAvg'];check(type(n) in (int,float) and math.isfinite(n) and 0<=n<=1000000);cv['usageAvg']=n
     clean_cats[k]=cv
    row={'source':entry['source'].strip(),'categories':clean_cats}
    if isinstance(entry.get('basis'),str) and entry['basis'].strip():row['basis']=entry['basis'].strip()[:120]
    if 'summary' in entry:
     s=entry['summary'];check(isinstance(s,dict) and set(s)<={'avgFee','compAvg'})
     cs={}
     if 'avgFee' in s:
      n=s['avgFee'];check(type(n) is int and 0<=n<1000000000);cs['avgFee']=n
     if 'compAvg' in s:
      n=s['compAvg'];check(type(n) in (int,float) and math.isfinite(n) and -100<=n<=10000);cs['compAvg']=n
     if cs:row['summary']=cs
    staged[m]=row
   db.setdefault('public_energy_benchmarks',{}).update(staged)
   db['status']=f'공개 부과명세서 기준 {len(staged)}개월 비교 자료 저장'
   save();return
  if a=='combined-records':
   db['status']=apply_records(db,x['packet'],now().strftime('%Y-%m-%d %H:%M KST'))
   if x['packet'].get('source')!='아파트아이 서버':
    for pack in x['packet'].get('months',[]):
     ms=db.get('report_sources',{}).get(pack['month'],{})
     for g,fields in pack.get('summary',{}).items():
      for k in fields:ms.get(g,{}).pop(k,None)
   save();return
  if a in ('manual-report','manual-visit','manual-cancel'):
   before=db.get('manual_reports',{}).get(x.get('month'),{}) if a=='manual-report' else {}
   db['status']=apply_manual(db,a,x,today())
   if a=='manual-report':
    current=db['manual_reports'][x['month']]
    for g,fields in db.get('report_sources',{}).get(x['month'],{}).items():
     for k in list(fields):
      if k not in current.get(g,{}) or before.get(g,{}).get(k)!=current[g][k]:fields.pop(k,None)
   save();return
  if a in ('rule-run-now','rule-run-selected'):
   check(x.get('confirmed') is True,'자동예약 즉시 시행을 확인하세요')
   enabled={key for key,r in db['rules'].items() if r.get('enabled')}
   check(enabled,'사용 중인 자동예약 규칙이 없습니다')
   selected=None
   if a=='rule-run-selected':
    keys=x.get('keys')
    check(isinstance(keys,list) and bool(keys) and len(keys)<=len(enabled) and all(isinstance(k,str) for k in keys),'시행할 규칙을 선택하세요')
    selected=set(keys)
    check(len(selected)==len(keys) and selected<=enabled,'선택한 규칙이 변경되었습니다. 다시 확인하세요')
   monthrun(today(),immediate=True,selected=selected);return
  if a in ('book','send','cancel'):
   check(network_ready(),'명시적 재로그인 전에 외부 요청 차단')
   launch_batch(a,prepare(a,x));return
  if a in ('summary-test','history-probe','range-probe','october-check','energy-api-audit'):
   raise ValueError('추가 API 탐색은 중단되었습니다')
  if a in ('login','parking','history','sync','summary-test','history-probe','range-probe','october-check','report-sync','parking-policy','favorites-refresh','token-check','energy-api-audit'):
   if a!='login':check(network_ready(),'명시적 재로그인 전에 외부 요청 차단')
   if a=='energy-api-audit':
    check(client.key and time.time()>=max(db.get('aftersync',0),db.get('afterhistory',0),db.get('afterreport-sync',0),getattr(client,'cool',0)),'조회 간격 또는 계정 연결 확인')
    db['energyApiAudit']={}
    db['aftersync']=db['afterhistory']=time.time()+900
    halt.clear();save()
   if a=='report-sync':
    check(time.time()>=max(db.get('aftersync',0),db.get('afterhistory',0),db.get('afterreport-sync',0)) and client.key,'조회 간격은 15분입니다. 계정 연결도 확인하세요')
    db['aftersync']=db['afterhistory']=time.time()+900
    halt.clear()
    save()
   if a=='october-check':
    check(not db.get('octoberCheckAttempt') and time.time()>=max(db.get('aftersync',0),db.get('afterhistory',0)) and client.key,'조회 간격 또는 계정 연결 확인')
    db['octoberCheckAttempt']=True
    db['aftersync']=db['afterhistory']=time.time()+900
    save()
   if a=='range-probe':
    check(not db.get('rangeProbeAttempt') and time.time()>=max(db.get('aftersync',0),db.get('afterhistory',0)) and client.key,'조회 간격 또는 계정 연결 확인')
    db['rangeProbeAttempt']=True
    db['rangeProbe']={}
    db['aftersync']=db['afterhistory']=time.time()+900
    halt.clear()
    save()
   if a=='history-probe':
    check(not db.get('historyProbeAttempt') and time.time()>=max(db.get('aftersync',0),db.get('afterhistory',0)) and client.key,'조회 간격 또는 계정 연결 확인')
    db['historyProbeAttempt']=True
    db['historyProbe']={}
    db['aftersync']=db['afterhistory']=time.time()+900
    halt.clear()
    save()
   if a=='summary-test':
    check(not db.get('summaryAttempt') and time.time()>=db.get('aftersync',0) and client.key,'조회 제한 또는 계정 연결을 확인하세요')
    db['summaryAttempt']=True
    db['aftersync']=time.time()+900
    db.pop('summaryCheck',None)
    save()
   if a=='login':
    check(time.time()>=db.get('loginAfter',0),'로그인 시도 후 1분간 기다려 주세요')
    db['loginAfter']=time.time()+60
   else:
    check(client.key,'아파트아이 계정을 먼저 연결하세요')
    if a=='parking':
     x['month']=x.get('month') or str(today())[:7]
     check(re.fullmatch(r'20[0-9]{2}-(0[1-9]|1[0-2])',x['month']),'조회 월을 확인하세요')
    check(time.time()>=db.get('after'+a+(x.get('month','') if a=='parking' else ''),0),'조회 간격은 15분입니다')
    db['after'+a+(x.get('month','') if a=='parking' else '')]=time.time()+900
   gate.acquire();threading.Thread(target=sync,args=(x,),daemon=True).start()
  elif a=='forget':client.clear();db['provider_paused']=True;db['status']='로그인 정보를 지웠습니다'
  elif a=='done':mark(x['key'])
  elif a=='prefs':
   db['terms']=[DEFAULT] if x.get('auto') else []
  elif a=='favorite':
   v=vehicle(x);color=x.get('color','#3978d8')
   check(isinstance(color,str) and re.fullmatch(r'#[0-9a-fA-F]{6}',color),'색상을 확인하세요')
   db['favorites'][v['car']]=dict(v,color=color)
  elif a=='refresh-settings':
   hours=int(x.get('parking',0))
   check(hours in (0,1,3,6,12,24))
   old=db['refresh_settings'].get('parking',0)
   db['refresh_settings']['parking']=hours
   if old!=hours:
    db.setdefault('refresh_due',{}).pop('parking',None)
    if hours:db['refresh_due']['parking']=next_due(hours)
   db['status']='방문주차 자동 조회 설정 저장'
  elif a=='monthly-settings':
   check(type(x.get('enabled')) is bool and type(x.get('notify')) is bool)
   allow={r['id'] for r in BILL_TARGETS};sel=x.get('targets',[])
   check(isinstance(sel,list) and all(isinstance(v,str) and v in allow for v in sel))
   check(not x['notify'] or bool(sel),'알림을 받을 기기를 선택해 주세요')
   db['monthly_billing'].update(enabled=x['enabled'],notify=x['notify'],targets=list(dict.fromkeys(sel)))
   db['status']='관리비 자동 조회 및 알림 설정 저장'
  elif a=='import':db['fees'].update(importrows(x['csv']))
  elif a=='bill':
   rows=[bill(r) for r in x['rows']];check(0<len(rows)<=120);db['fees'].update(rows)
  elif a=='plan':
   ds=dates(x['start'],x['end'],x['days']);check(ds,"선택한 요일이 기간에 없습니다")
   n=add(vehicle(x),ds,'직접');db['status']=f"{n}건 추가 · 중복 {len(ds)-n}건 제외"
  elif a=='rule':
   v=vehicle(x);check(x['days'] and set(x['days'])<=set(range(7)))
   auto=x.get('execute') is True
   if auto:check(network_ready() and DEFAULT in db['terms'] and x.get('confirmed') is True,'계정 연결과 동의 확인이 필요합니다')
   day=31;at='12:00'
   check(1<=day<=31 and re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',at),'실행 날짜와 시간을 확인하세요')
   db['rules'][v['car']]=dict(v,days=x['days'],enabled=True,execute=auto,last=str(today())[:7],day=day,time=at)
  elif a=='remove':
   group=x['group'];check(group in ('favorites','rules','queue'))
   k=x['key'];row=db[group][k]
   if group=='queue':
    check(row['status'] in ('대기','확인 필요','결과 확인 필요','기한 지남'))
    if (db['pending'] or {}).get('key')==k:db['pending']=None
   del db[group][k]
  elif a=='change':
   check(x['labels'] and x['labels']==db.get('pending'))
   if x['remember'] and x['labels'] not in db['terms']:db['terms'].append(x['labels'])
   db['once']=x['labels'] if not x['remember'] else None
   db['pending']=None
  elif a=='toggle': 
   r=db['rules'][x['key']];r['enabled']=not r['enabled']
  else:raise ValueError()
  save()
def timer():
 time.sleep(60)
 while True:
  try:
   with lock:
    if not gate.locked():
     monthrun(today());monthly_bill_tick();auto_refresh()
  except Exception:message("예약 일정 확인 필요")
  time.sleep(10)
class HTTP(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,v,code=200):
  html=isinstance(v,bytes)
  if not html:v=json.dumps(v,ensure_ascii=False).encode()
  self.send_response(code);self.send_header("Content-Type",("text/html" if html else "application/json")+"; charset=utf-8")
  self.send_header("Cache-Control","no-store");self.send_header('X-Content-Type-Options','nosniff')
  self.send_header("Content-Length",str(len(v)));self.end_headers();self.wfile.write(v)
 def allowed(self):return self.client_address[0]==os.getenv('INGRESS','172.30.32.2')
 def do_GET(self):
  if not self.allowed():return self.send({},403)
  if self.path=='/state':
   with lock:return self.send(state())
  if self.path.split('?')[0]=='/':return self.send(Path("index.html").read_bytes())
  self.send({},404)
 def do_POST(self):
  if not self.allowed() or self.path!='/act' or self.headers.get('X-App')!=token:return self.send({},403)
  try:
   n=int(self.headers['Content-Length']);check(0<n<=200000);act(json.loads(self.rfile.read(n)))
   self.send({"ok":True})
  except (KeyError,TypeError,AttributeError,ValueError) as e:self.send({"error":str(e)[:100] if isinstance(e,ValueError) else "입력을 확인하세요"},400)
if __name__=='__main__':
 if not db.get('reportCacheSeeded'):
  fill_cache(db,now().strftime('%Y-%m-%d %H:%M KST'));db['reportCacheSeeded']=True
 if db.get('visitMonth') and db['visitMonth'] not in db['parking_months']:
  m=db['visitMonth'];db['parking_months'][m]=dict(visits=db.get('visits',[]),remaining=db.get('remaining',''),policy=db.get('policy',{}),last=db.get('last',''))
 if db['status'].startswith('로컬 모드'):db['status']=initial()['status']
 for run in db.get('parking_month_runs',{}).values():
  if run.get('status')=='진행 중':run['status']='중단 · 확인 필요'
 for r in db['queue'].values():
  if r['status'] in ('진행 중','결과 확인 필요'):r['status']='결과 확인 필요';db['auto']=False
 save()
 threading.Thread(target=timer,daemon=True).start()
 threading.Thread(target=monthly.mqtt_loop,args=(db,lock),daemon=True).start()
 threading.Thread(target=parking_notice.mqtt_loop,args=(db,lock),daemon=True).start()
 threading.Thread(target=alert_notice.mqtt_loop,args=(db,lock),daemon=True).start()
 ThreadingHTTPServer(('0.0.0.0',8099),HTTP).serve_forever()
