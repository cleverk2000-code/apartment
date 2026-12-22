import calendar, datetime as dt, json, os, re, threading, time, secrets, tempfile
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from manual import SCHEMA, apply as apply_manual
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
def initial():
 return dict(fees={},favorites={},rules={},queue={},manual_reports={},manual_visits={},terms=[DEFAULT],pending=None,status="계정을 연결하면 예약과 취소를 실행할 수 있습니다",remaining="",last="",auto=False,updated="",delay=90)
db=initial()
if path.exists():db.update(json.loads(path.read_text()))
def save():
 with lock:
  with tempfile.NamedTemporaryFile(dir=root,delete=False,mode='w') as f:
   json.dump(db,f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
  os.replace(f.name,path)
def state():
 with lock:return dict(db,manual_schema=SCHEMA,busy=gate.locked(),connected=bool(client.key),stored=bool(client.login_data),months=months(),csv=csvdata(),today=str(today()),token=token)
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
def monthrun(day):
 ready=[]
 for rule in db['rules'].values():
  m=str(day)[:7]
  if rule['enabled'] and day.day==1 and rule.get('last')!=m:
   end=day.replace(day=calendar.monthrange(day.year,day.month)[1])
   ds=dates(str(day),str(end),rule['days'])
   add(vehicle(rule),ds,'매월');rule['last']=m
   if rule.get('execute'):
    ready.extend(dict(vehicle(rule),date=d) for d in ds if db['queue'][rule['car']+'@'+d]['status']=='대기' and db['queue'][rule['car']+'@'+d]['source']=='매월')
   save()
 if ready:
  if client.key and DEFAULT in db['terms'] and not gate.locked():launch_batch('book',ready)
  else:message('매월 일정 대기 · 로그인 또는 동의 상태 확인 필요')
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
client=Client(root)
halt=threading.Event()
def monthid(x):
 m=x.replace('-','')
 check(re.fullmatch(r'20[0-9]{2}(0[1-9]|1[012])',m),'조회 월을 확인하세요')
 return m
def refresh(m):
 visits,rem=client.parking(monthid(m))
 with lock:
  db.update(visits=visits,visitMonth=m,remaining=rem,last=now().strftime('%m.%d %H:%M'))
  save()
 return visits
def identity(row):
 return (row['car'],row['date'],row['id'])
def eligible(r):
 return r.get('canCancel') and r['date']>=str(today()) and r.get('id')
def prepare(action,x):
 check(client.key,'설정에서 아파트아이 계정을 먼저 연결하세요')
 check(x.get('confirmed') is True,'전송할 내역을 확인하세요')
 if action=='cancel':
  ids=x['ids']
  check(isinstance(ids,list) and 0<len(ids)<=31 and len(set(ids))==len(ids))
  rows=[r.copy() for r in db.get('visits',[]) if eligible(r) and r['id'] in ids]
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
def batch(action,rows):
 cancel=action=='cancel'
 ok=skip=0
 current=None
 sent=False
 try:
  for i,r in enumerate(rows):
   if halt.is_set():break
   sent=False;current=None
   k=r['car']+'@'+r['date']
   m=r['date'][:7]
   with lock:
    db['status']=f"{'취소' if cancel else '예약'} {i+1}/{len(rows)} · {r['date']} 확인 중"
    save()
   before=refresh(m)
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
   sent=True
   if cancel:client.cancel(r['id'])
   else:client.reserve(r)
   after=refresh(m)
   if cancel:
    verified=not any(v['id']==r['id'] or (v['car']==r['car'] and v['date']==r['date']) for v in after)
   else:
    verified=any(v['car']==r['car'] and v['date']==r['date'] for v in after)
   if not verified:raise Issue('서버 반영 미확인 · 자동 재시도 중지')
   with lock:
    current.update(status='취소 확인' if cancel else '예약 확인',reason='')
    ok+=1;sent=False;save()
  message(('중지 · ' if halt.is_set() else '')+('취소' if cancel else '예약')+f' 확인 {ok}건 · 중복 {skip}건 · 미처리 {len(rows)-ok-skip}건')
 except Exception as exc:
  detail=str(exc) if isinstance(exc,Issue) else '통신 또는 응답 형식 확인 필요'
  message(f'{detail} · 완료 {ok}건 · 중복 {skip}건'+(' · 마지막 요청은 재전송 전에 공식 앱 확인' if sent else ''))
 finally:
  gate.release()
def launch_batch(a,rows):
 check(gate.acquire(False),'다른 요청 진행 중')
 halt.clear()
 db['status']=f'{len(rows)}건 확인 시작'
 threading.Thread(target=batch,args=(a,rows),daemon=True).start()

def sync(x):
 try:
  a=x['action']
  if a=='login':
   message("휴대폰 계정 로그인 중");client.login(x);message("연결됨 · 원하는 항목을 동기화하세요");return
  if not client.key:raise Issue('설정에서 휴대폰 계정 로그인 또는 재로그인을 진행하세요')
  if a=='parking':
   visits=refresh(x.get('month') or str(today())[:7])
   favs=client.favorites();n=0
   with lock:
    for r in favs:
     try:v=vehicle(r)
     except (ValueError,TypeError,AttributeError):continue
     db['favorites'].setdefault(v['car'],v);n+=1
   message(f'방문 내역 {len(visits)}건 · 즐겨찾기 {n}/{len(favs)}건 확인');return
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
  check(not gate.locked(),'동기화가 진행 중입니다')
  if a in ('manual-report','manual-visit','manual-cancel'):
   db['status']=apply_manual(db,a,x,today());save();return
  if a in ('book','send','cancel'):
   launch_batch(a,prepare(a,x));return
  if a in ('login','parking','history','sync'):
   if a=='login':
    check(time.time()>=db.get('loginAfter',0),'로그인 시도 후 1분간 기다려 주세요')
    db['loginAfter']=time.time()+60
   else:
    check(client.key,'아파트아이 계정을 먼저 연결하세요')
    if a=='parking':monthid(x.get('month') or str(today())[:7])
    check(time.time()>=db.get('after'+a+(x.get('month','') if a=='parking' else ''),0),'조회 간격은 15분입니다')
    db['after'+a+(x.get('month','') if a=='parking' else '')]=time.time()+900
   gate.acquire();threading.Thread(target=sync,args=(x,),daemon=True).start()
  elif a=='forget':client.clear();db['status']='로그인 정보를 지웠습니다'
  elif a=='done':mark(x['key'])
  elif a=='prefs':
   db['terms']=[DEFAULT] if x.get('auto') else []
  elif a=='favorite':
   v=vehicle(x);db['favorites'][v['car']]=v
  elif a=='import':db['fees'].update(importrows(x['csv']))
  elif a=='bill':
   rows=[bill(r) for r in x['rows']];check(0<len(rows)<=120);db['fees'].update(rows)
  elif a=='plan':
   ds=dates(x['start'],x['end'],x['days']);check(ds,"선택한 요일이 기간에 없습니다")
   n=add(vehicle(x),ds,'직접');db['status']=f"{n}건 추가 · 중복 {len(ds)-n}건 제외"
  elif a=='rule':
   v=vehicle(x);check(x['days'] and set(x['days'])<=set(range(7)))
   auto=x.get('execute') is True
   if auto:check(client.key and DEFAULT in db['terms'] and x.get('confirmed') is True,'계정 연결과 동의 확인이 필요합니다')
   db['rules'][v['car']]=dict(v,days=x['days'],enabled=True,execute=auto,last=str(today())[:7])
  elif a=='remove':
   group=x['group'];check(group in ('favorites','rules','queue'))
   k=x['key'];row=db[group][k]
   if group=='queue':
    check(row['status'] in ('대기','확인 필요','기한 지남'))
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
 while True:
  try:
   with lock:
    if not gate.locked():monthrun(today())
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
 if db['status'].startswith('로컬 모드'):db['status']=initial()['status']
 for r in db['queue'].values():
  if r['status'] in ('진행 중','결과 확인 필요'):r['status']='결과 확인 필요';db['auto']=False
 save()
 threading.Thread(target=timer,daemon=True).start()
 ThreadingHTTPServer(('0.0.0.0',8099),HTTP).serve_forever()
