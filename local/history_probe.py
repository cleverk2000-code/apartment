"""Read-only billing availability check, using three fixed documented GET paths."""
import random, re, time
from client import Issue

def ym(v):
    s=str(v or '').replace('-','')
    return s[:4]+'-'+s[4:] if re.fullmatch(r'20[0-9]{2}(0[1-9]|1[0-2])',s) else ''

def money(v):
    s=str(v).replace(',','')
    return int(s) if re.fullmatch(r'-?[0-9]{1,10}',s) else None

def payment_rows(h):
    if not isinstance(h,list):return []
    out=[]
    for r in h:
        if not isinstance(r,dict):continue
        month=ym(r.get('billYm'))
        if not month:continue
        row=dict(month=month)
        if money(r.get('amt')) is not None:row['amount']=money(r['amt'])
        p=str(r.get('payDate',''))
        if re.fullmatch(r'20[0-9]{6}|20[0-9]{2}-[0-9]{2}-[0-9]{2}',p):row['paidDate']=p
        if isinstance(r.get('stateName'),str):row['state']=r['stateName'][:40]
        out.append(row)
    return out

def detail_data(h):
    if not isinstance(h,dict):return dict(month='',items={},itemCount=0)
    rows=h.get('detail')
    rows=rows if isinstance(rows,list) else []
    items={}
    months={ym(h.get('billYm'))}-{''}
    for r in rows:
        if not isinstance(r,dict):continue
        m=ym(r.get('billYm'))
        if m:months.add(m)
        name=r.get('itemName')
        fee=money(r.get('fee'))
        if isinstance(name,str) and name.strip() and fee is not None:
            name=name.strip()[:120]
            if name not in items:items[name]=fee
    return dict(month=next(iter(months)) if len(months)==1 else '',items=items,itemCount=len(rows))

def run(client,db,lock,save,today,halt):
    # Most recent complete month, one year earlier. Use only known routes.
    current=ym(db.get('summaryCheck',{}).get('month'))
    if not current:raise Issue('최근 고지월을 먼저 확인하세요')
    prior=f'{int(current[:4])-1:04d}'+current[4:]
    paths=[('payment','/v3/api/management-fee/payment/001'),
           ('detail','/v3/api/management-fee/history'),
           ('prior','/v3/api/management-fee/history/'+prior.replace('-',''))]
    for i,(label,path) in enumerate(paths):
        if i and halt.wait(random.uniform(12,18)):break
        if halt.is_set():break
        report=dict(outcome='started')
        with lock:
            db['historyProbe'][label]=report;save()
        try:
            h=client.call(path)
        except Issue as exc:
            # Do not retry an unsuccessful endpoint. Stop on rate limit, auth or transport errors.
            m=re.fullmatch(r'조회 중단 · HTTP (400|404)',str(exc))
            report=dict(outcome='HTTP '+m.group(1) if m else 'stopped')
            with lock:db['historyProbe'][label]=report;save()
            if m:continue
            raise
        report=dict(outcome='ok',shape=type(h).__name__)
        with lock:
            if label=='payment':
                rows=payment_rows(h)
                dates=sorted({r['month'] for r in rows})
                amounts=sorted({r['month'] for r in rows if 'amount' in r})
                db['paymentHistory']=rows
                report.update(months=dates,amountMonths=amounts,count=len(rows),hasPrior=prior in dates)
            else:
                detail=detail_data(h)
                report.update(month=detail['month'],itemCount=detail['itemCount'],amountItems=len(detail['items']),matches=(detail['month']==(current if label=='detail' else prior)))
                db.setdefault('billingDetailProbe',{})[label]=detail
                # Attach details only when server explicitly identifies the bill month and
                # an independently verified existing total is available.
                existing=db['fees'].get(detail['month'])
                if existing and existing.get('source')=='아파트아이' and report['matches'] and detail['items'] and not existing.get('items'):
                    existing['items']=detail['items']
            db['historyProbe'][label]=report
            save()
