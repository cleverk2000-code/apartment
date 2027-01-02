"""Independent HA-local MQTT error/cooldown alert publisher; never calls external APIs."""
import datetime as dt, json, os, time, urllib.request

TOPIC='apti_local/system/alert'
DEDUP_SECONDS=600
TZ=dt.timezone(dt.timedelta(hours=9))

def _now():
    return dt.datetime.now(TZ)

def _fmt_kst(ts):
    if not ts or ts<=0:return ''
    return dt.datetime.fromtimestamp(ts,TZ).strftime('%m.%d %H:%M')

def record(db,kind,title,message,cooldown_until=0,now_fn=None):
    """Record a deduplicated error/cooldown alert for local MQTT push."""
    clock=(now_fn or _now)()
    ts=clock.timestamp()
    dedup=db.setdefault('alert_dedup',{})
    prev=dedup.get(kind)
    cool=int(cooldown_until) if cooldown_until and cooldown_until>ts else 0
    if isinstance(prev,dict):
        prev_ts=float(prev.get('ts',0))
        prev_cool=int(prev.get('cool',0))
        if ts-prev_ts<DEDUP_SECONDS:
            if kind not in ('blocked_403','rate_limit','circuit_breaker') or abs(cool-prev_cool)<60:
                return None
    seq=int(db.get('alert_seq',0))+1
    db['alert_seq']=seq
    aid=f"{clock.strftime('%Y%m%d%H%M%S')}-{seq:04d}"
    cool_str=_fmt_kst(cool)
    msg=str(message or '').strip()[:220]
    if cool_str and cool_str not in msg:
        msg=(msg+f' (해제 예정 {cool_str} KST)')[:220]
    alert=dict(
        id=aid,
        kind=str(kind)[:32],
        title=str(title or '아파트아이 알림').strip()[:80],
        message=msg,
        cooldown_until=cool_str,
        at=clock.strftime('%Y-%m-%d %H:%M:%S KST'),
    )
    db['alert_notice']=alert
    dedup[kind]=dict(ts=ts,cool=cool,id=aid)
    return alert

def mqtt_loop(db,lock):
    from paho.mqtt import client as mqtt
    with lock:
        existing=db.get('alert_notice')
        last_sent=existing.get('id') if isinstance(existing,dict) else None
    while True:
        c=None
        try:
            req=urllib.request.Request('http://supervisor/services/mqtt',headers={'Authorization':'Bearer '+os.environ['SUPERVISOR_TOKEN']})
            with urllib.request.urlopen(req,timeout=10) as res: broker=json.load(res)['data']
            c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='apti-local-alert')
            if broker.get('username'):c.username_pw_set(broker['username'],broker.get('password',''))
            if broker.get('ssl'):c.tls_set()
            c.connect(broker['host'],int(broker['port']),60);c.loop_start()
            for _ in range(40):
                if c.is_connected():break
                time.sleep(.25)
            while c.is_connected():
                with lock:
                    notice=db.get('alert_notice')
                    nid=notice.get('id') if isinstance(notice,dict) else None
                    payload=json.dumps(notice,ensure_ascii=False,sort_keys=True) if nid and nid!=last_sent else None
                if payload is not None:
                    q=c.publish(TOPIC,payload,qos=1,retain=False)
                    q.wait_for_publish(timeout=5)
                    if not q.is_published():raise RuntimeError('publish not acknowledged')
                    last_sent=nid
                time.sleep(5)
        except Exception:
            time.sleep(20)
        finally:
            if c:
                try:c.disconnect();c.loop_stop()
                except Exception:pass
        time.sleep(5)
