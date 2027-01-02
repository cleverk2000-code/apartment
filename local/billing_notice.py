"""Monthly management bill scheduler; one summary read/day until verified new bill.
Only the HA-local MQTT broker is used. The official app login is never replaced."""
import datetime as dt, json, os, random, re, time, urllib.request
from pathlib import Path
from client import Issue
from report_sync import SOURCE, flag, map_fields, day, merge_summary, merge_rows, detail_values, item_rows
from history_probe import ym, money

ENTITY='sensor.apti_bill_month'
TOPIC='apti_local/billing/current'
DISCOVERY='homeassistant/sensor/apti_local_bill/month/config'
MONTH_RE=re.compile(r'20\d{2}-(0[1-9]|1[0-2])')
SERVICE_RE=re.compile(r'notify\.(?:mobile_app_[a-z0-9_]+|sm_s938n)')

def target_month(clock):
    return (clock.date().replace(day=1)-dt.timedelta(days=1)).isoformat()[:7]

def targets_from_file(path='/app/billing-targets.json'):
    try:
        data=json.loads(Path(path).read_text())
        return [dict(id=r['id'],label=str(r['label'])[:80]) for r in data if isinstance(r,dict) and SERVICE_RE.fullmatch(r.get('id',''))]
    except (OSError,ValueError,TypeError,KeyError):return []

def cached(db,month):
    if not MONTH_RE.fullmatch(month):return None
    row=db.get('fees',{}).get(month,{})
    if row.get('source') not in ('아파트아이',SOURCE):return None
    amt=money(row.get('total'))
    values=db.get('manual_reports',{}).get(month,{}).get('billing',{})
    sources=db.get('report_sources',{}).get(month,{}).get('billing',{})
    due=day(values.get('due_date')) if sources.get('due_date')==SOURCE else None
    if amt is None or amt<0 or not due or due[:7]<=month:return None
    return dict(month=month,amount=amt,due_date=due)

def latest_cached(db):
    return next((v for k in sorted(db.get('fees',{}),reverse=True) if (v:=cached(db,k))),None)

def init_settings(db,targets,clock):
    if 'monthly_billing' not in db:
        # Installation is not a new bill; never notify for old cached data.
        prev=target_month(clock)
        existing=latest_cached(db)
        baseline=max(prev,existing['month'] if existing else '')
        galaxy=[x['id'] for x in targets if 's938' in x['id'] or 'galaxy' in x['id'].lower()]
        # Only the specifically requested phone is selected by default.
        exact=[x['id'] for x in targets if 'sm_s938n' in x['id']]
        chosen=(exact or galaxy)[:1]
        db['monthly_billing']=dict(enabled=True,notify=bool(chosen),targets=chosen,processed_month=baseline,
            attempted='',last_checked='',status='다음 달 고지서 확인 대기',notice=None)
    # Old hourly billing polling must not remain active. Parking is untouched.
    db.setdefault('refresh_settings',{})['billing']=0
    db.get('refresh_due',{}).pop('billing',None)
    cfg=db['monthly_billing']
    valid={r['id'] for r in targets}
    cfg['targets']=[s for s in cfg.get('targets',[]) if s in valid]
    return cfg

def schedule_due(db,clock):
    cfg=db['monthly_billing']; month=target_month(clock); day_iso=clock.date().isoformat()
    if not (cfg.get('enabled') is True and 19<=clock.day<=23 and cfg.get('processed_month','')<month and cfg.get('attempted')!=day_iso):
        return False
    if cfg.get('jitter_day')!=day_iso or not isinstance(cfg.get('jitter_minute'),int) or not (5<=cfg['jitter_minute']<=55):
        cfg['jitter_day']=day_iso
        cfg['jitter_minute']=random.randint(5,55)
    return (clock.hour,clock.minute)>=(11,cfg['jitter_minute'])

def parse_summary(raw,month):
    if not isinstance(raw,dict) or ym(raw.get('billYm'))!=month:return None
    if flag(raw.get('isExpectedBill')) is True:return None
    fields=map_fields('billing',raw,{'bill_total':'monthFee','due_amount':'bfDueFee','previous_total':'bfMonthFee','autopay':'autoTransferYN'})
    if 'bill_total' not in fields or fields['bill_total']<0:return None
    dates={day(x.get('endDate')) for x in raw.get('paymentInformation',[]) if isinstance(x,dict)} if isinstance(raw.get('paymentInformation'),list) else set()
    dates={x for x in dates if x and x[:7]>month}
    if len(dates)!=1:return None
    fields['due_date']=next(iter(dates))
    energy=map_fields('energy',raw.get('energyCondition'),{'own':'myFee','average':'avgFee','usage_vs_avg':'compAvg'})
    return fields,energy

def update(client,db,lock,save,clock,stop):
    month=target_month(clock);stamp=clock.strftime('%Y-%m-%d %H:%M KST')
    # Called after a persisted daily attempt marker is set; no automatic relogin.
    with lock:
        old=cached(db,month)
    if old:
        # Manual provider sync already supplied a real bill: do not make another request.
        with lock:complete(db,old,stamp,'저장된 신규 고지서 확인');save()
        return
    summary=client.call('/api/v2/manage/home')
    data=parse_summary(summary,month)
    if not data:
        with lock:db['monthly_billing']['status']='신규 확정 고지서 미확인';save()
        return
    fields,energy=data
    details=[];detail_ok=False
    # All itemization is fetched only after a new summary is proven.
    try:
        if not stop.wait(random.uniform(6,12)):
            detail=client.call('/v3/api/management-fee/history')
            if isinstance(detail,dict) and ym(detail.get('billYm'))==month:
                details=item_rows(detail)
                # Conflicting total or empty detail must not replace good values.
                dtot=money(detail.get('monthFee'))
                if details and (dtot is None or dtot==fields['bill_total']):
                    b,en=detail_values(details);fields.update(b);energy.update(en)
                    fields.update(map_fields('billing',detail,{'paid':'paymentCompleted'}))
                    fields.update(map_fields('billing',detail.get('discount'),{'discount':'discountFee'}))
                    detail_ok=True
    except Issue:pass # Verified summary is not discarded on detail error.
    with lock:
        existing=db.setdefault('fees',{}).setdefault(month,dict(items={}))
        if existing.get('source')=='직접 입력':
            db['monthly_billing']['status']='직접 입력 내역 유지 · 자동 저장 안 함';save();return
        merge_summary(db,month,'billing',fields,stamp)
        merge_summary(db,month,'energy',energy,stamp)
        if detail_ok:
            merge_rows(db,month,'items',details,stamp)
            existing['items']={r['name']:r['amount'] for r in details if 'amount' in r}
        existing.update(total=fields['bill_total'],source='아파트아이')
        db['updated']=clock.strftime('%m.%d %H:%M')
        bill=dict(month=month,amount=fields['bill_total'],due_date=fields['due_date'])
        complete(db,bill,stamp,'고지서 갱신 완료' if detail_ok else '고지서 요약 갱신 · 상세 내역 미확인')
        save()

def complete(db,bill,stamp,status):
    cfg=db['monthly_billing'];month=bill['month']
    if month<=cfg.get('processed_month',''):return
    cfg['processed_month']=month;cfg['status']=status
    cfg['notice']=dict(bill,updated=stamp,enabled=bool(cfg.get('notify')),targets=list(cfg.get('targets',[])))

def payload(db):
    last=latest_cached(db)
    cfg=db.get('monthly_billing',{})
    p=dict(last or dict(month='unknown'))
    # A verified summary can be present even when a user-local field has priority.
    notice=cfg.get('notice')
    if isinstance(notice,dict) and MONTH_RE.fullmatch(notice.get('month','')):
        if not last or notice['month']>=last['month']:
            p.update({k:notice[k] for k in ('month','amount','due_date')})
        p['notice']=notice
    p['last_checked']=cfg.get('last_checked','')
    p['status']=cfg.get('status','')
    p['auto_enabled']=cfg.get('enabled') is True
    return p

def mqtt_loop(db,lock):
    # Service discovery asks only for the broker credential exposed by Supervisor.
    from paho.mqtt import client as mqtt
    config=dict(name='아파트아이 관리비 고지월',unique_id='apti_local_bill_month_v1',default_entity_id=ENTITY,
       state_topic=TOPIC,value_template='{{ value_json.month }}',json_attributes_topic=TOPIC,
       icon='mdi:receipt-text-outline',device=dict(identifiers=['apti_local_billing'],name='아파트아이 관리비'))
    while True:
        c=None
        try:
            req=urllib.request.Request('http://supervisor/services/mqtt',headers={'Authorization':'Bearer '+os.environ['SUPERVISOR_TOKEN']})
            with urllib.request.urlopen(req,timeout=10) as res: broker=json.load(res)['data']
            c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='apti-local-billing')
            if broker.get('username'):c.username_pw_set(broker['username'],broker.get('password',''))
            # Local HA Supervisor-provisioned MQTT only.
            if broker.get('ssl'):c.tls_set()
            c.connect(broker['host'],int(broker['port']),60);c.loop_start()
            previous=None
            for _ in range(40):
                if c.is_connected():break
                time.sleep(.25)
            while True:
                if not c.is_connected():
                    time.sleep(1)
                    if not c.is_connected():raise RuntimeError('mqtt disconnected')
                if previous is None:
                    q=c.publish(DISCOVERY,json.dumps(config,ensure_ascii=False),qos=1,retain=True)
                    q.wait_for_publish(timeout=5)
                    if not q.is_published():raise RuntimeError('discovery unacknowledged')
                with lock:data=json.dumps(payload(db),ensure_ascii=False,sort_keys=True)
                if data!=previous:
                    q=c.publish(TOPIC,data,qos=1,retain=True);q.wait_for_publish(timeout=5)
                    if not q.is_published():raise RuntimeError('publish unacknowledged')
                    previous=data
                time.sleep(10)
        except Exception:
            # Never log credentials, billing payload, or target identifiers.
            time.sleep(20)
        finally:
            if c:
                try:c.disconnect();c.loop_stop()
                except Exception:pass
