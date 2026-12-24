"""Independent HA-local MQTT completion event; never calls the parking provider."""
import json, os, time, urllib.request
TOPIC='apti_local/parking/monthly_complete'
def mqtt_loop(db,lock):
    from paho.mqtt import client as mqtt
    while True:
        c=None
        try:
            req=urllib.request.Request('http://supervisor/services/mqtt',headers={'Authorization':'Bearer '+os.environ['SUPERVISOR_TOKEN']})
            with urllib.request.urlopen(req,timeout=10) as res: broker=json.load(res)['data']
            c=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='apti-local-parking')
            if broker.get('username'):c.username_pw_set(broker['username'],broker.get('password',''))
            if broker.get('ssl'):c.tls_set()
            c.connect(broker['host'],int(broker['port']),60);c.loop_start()
            previous=None
            for _ in range(40):
                if c.is_connected():break
                time.sleep(.25)
            while c.is_connected():
                with lock:
                    notice=db.get('parking_notice')
                    data=json.dumps(notice,ensure_ascii=False,sort_keys=True) if isinstance(notice,dict) and notice.get('complete') is True else None
                if data is not None and data!=previous:
                    q=c.publish(TOPIC,data,qos=1,retain=True);q.wait_for_publish(timeout=5)
                    if not q.is_published():raise RuntimeError('publish not acknowledged')
                    previous=data
                time.sleep(5)
        except Exception:
            time.sleep(20)
        finally:
            if c:
                try:c.disconnect();c.loop_stop()
                except Exception:pass
        time.sleep(5)
