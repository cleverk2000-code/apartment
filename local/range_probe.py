"""Check the official management and analysis GET resources once, honoring the UI's period restriction."""
import random, re
from client import Issue
from history_probe import ym, money

MAIN='/v3/api/management-fee/main'
ANALYSIS='/v3/api/management-fee/analysis'

def asdict(value):
    return value if isinstance(value,dict) else {}

def range_from(h,main):
    h=asdict(h);r=asdict(h.get('managementFeeInfo')) if main else h
    restriction=(asdict(h.get('electronicBillInfo')).get('notificationYN')=='Y' if main else h.get('electronicBillTooltipYN')=='Y')
    return dict(start=ym(r.get('startBillYm')),last=ym(r.get('lastBillYm')),restricted=restriction)

def chart_from(h):
    p=asdict(asdict(h).get('mgmtFeeProgress'))
    rows=p.get('chart')
    if not isinstance(rows,list):return {}
    raw={};conflicts=set()
    for r in rows:
        if not isinstance(r,dict):continue
        m=ym(r.get('billYm'));n=money(r.get('monthFee'))
        if m and n is not None and n>=0:
            if m in raw and raw[m]!=n:conflicts.add(m)
            raw[m]=n
    return {m:n for m,n in raw.items() if m not in conflicts}

def range_run(client,db,lock,save,today,halt):
    def record(label,report):
        with lock:db['rangeProbe'][label]=report;save()
    def query(label,path):
        record(label,dict(outcome='started'))
        try:return client.call(path)
        except Issue as exc:
            m=re.fullmatch(r'조회 중단 · HTTP (400|404)',str(exc))
            record(label,dict(outcome='HTTP '+m.group(1) if m else 'stopped'))
            if m:return None
            raise
    h=query('main',MAIN)
    main={}
    if h is not None:
        main=range_from(h,True)
        payment=asdict(asdict(h).get('paymentInfo'))
        info=asdict(asdict(h).get('managementFeeInfo'))
        record('main',dict(outcome='ok',shape=type(h).__name__,**main,total=money(payment.get('monthFee')) is not None))
        # The latest range and one historical amount check are separate from verified chart data.
    if halt.wait(random.uniform(12,18)):return
    h=query('analysis',ANALYSIS)
    analysis={}
    if h is not None:
        analysis=range_from(h,False)
        chart=chart_from(h)
        accepted={m:n for m,n in chart.items() if m<=str(today())[:7]}
        with lock:
            db['billingChart']=accepted
            for m,n in accepted.items():
                if m not in db['fees']:db['fees'][m]=dict(total=n,items={},source='아파트아이')
            if accepted:db['updated']=str(today())
            save()
        record('analysis',dict(outcome='ok',shape=type(h).__name__,**analysis,months=sorted(accepted),count=len(accepted)))
    if main.get('restricted') or analysis.get('restricted'):
        record('sample',dict(outcome='restricted'));return
    start=main.get('start');last=main.get('last')
    if not start or not last or start>=last:
        record('sample',dict(outcome='no verified range'));return
    requested=f'{int(last[:4])-1:04d}'+last[4:]
    target=requested if start<=requested<last else start
    if halt.wait(random.uniform(12,18)):return
    h=query('sample',MAIN+'/'+target.replace('-',''))
    if h is None:return
    p=asdict(asdict(h).get('paymentInfo'));i=asdict(asdict(h).get('managementFeeInfo'))
    candidates={ym(asdict(h).get('billYm')),ym(p.get('billYm')),ym(i.get('billYm'))}-{''}
    actual=next(iter(candidates)) if len(candidates)==1 else ''
    total=money(p.get('monthFee'))
    chart_total=db.get('billingChart',{}).get(target)
    verified=actual==target and total is not None and total>=0
    with lock:
        if verified and target not in db['fees']:
            db['fees'][target]=dict(total=total,items={},source='아파트아이')
        db['rangeProbe']['sample']=dict(outcome='ok',target=target,month=actual,total=total is not None,verified=verified,matchesChart=chart_total is not None and chart_total==total)
        save()
