"""Read-only provider data mapping. Unknown fields remain absent; no payment or reservation actions."""
import datetime as dt
import json,math,random,re
from client import Issue
from history_probe import ym,money
from manual import SCHEMA,scalar
from records import GROUPS,KEYS,prepare

SOURCE='아파트아이 서버'
def obj(v):return v if isinstance(v,dict) else {}
def num(v):
    if isinstance(v,bool) or v is None:return None
    try:
        n=float(str(v).replace(',','').strip())
        return n if math.isfinite(n) else None
    except (TypeError,ValueError,OverflowError):return None
def flag(v):
    if type(v) is bool:return v
    if str(v).strip().upper() in ('Y','TRUE','1'):return True
    if str(v).strip().upper() in ('N','FALSE','0'):return False
    return None
def day(v):
    s=str(v or '').strip()
    if re.fullmatch(r'20\d{6}',s):s=s[:4]+'-'+s[4:6]+'-'+s[6:]
    if not re.fullmatch(r'20\d{2}-\d{2}-\d{2}',s):return None
    try: return dt.date.fromisoformat(s).isoformat()
    except ValueError:return None
def stamp(v):
    s=str(v or '').strip()
    if re.fullmatch(r'20\d{10}(\d{2})?',s):s=s[:4]+'-'+s[4:6]+'-'+s[6:8]+'T'+s[8:10]+':'+s[10:12]
    elif re.fullmatch(r'20\d{2}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?',s):s=s[:10]+'T'+s[11:16]
    else:return None
    try:return dt.datetime.fromisoformat(s).isoformat(timespec='minutes')
    except ValueError:return None
def convert(v,kind):
    if v is None or v=='':return None
    if kind=='flag':v=flag(v)
    elif kind=='month':v=ym(v) or None
    elif kind=='date':v=day(v)
    elif kind=='money':v=money(v)
    elif kind=='count':
        n=num(v);v=int(n) if n is not None and n.is_integer() else None
    elif kind=='amount':v=num(v)
    elif kind=='text':v=v.strip() if isinstance(v,str) else None
    if v is None:return None
    try:return scalar(v,kind)
    except (ValueError,TypeError):return None

def map_fields(group,source,mapping):
    res={}
    for dest,key in mapping.items():
        val=convert(obj(source).get(key),SCHEMA[group][dest][1])
        if val is not None:res[dest]=val
    return res

def clean_name(s):
    return re.sub(r'[\s·ㆍ()]+','',s).lower() if isinstance(s,str) else ''
ALIASES={
    'electricity':('전기료','전기요금','전기세','세대전기료','세대전기요금'),
    'water':('수도료','수도요금','수도세','세대수도료'),
    'hot_water':('급탕료','온수료','급탕요금','온수요금','급탕비'),
    'heat':('난방료','난방비','난방요금','세대난방비'),
    'gas':('가스료','가스요금','가스비'),
}
def detail_values(rows):
    billing,energy={},{}
    for group,aliases in ALIASES.items():
        matched=[r for r in rows if clean_name(r.get('name')) in {clean_name(a) for a in aliases}]
        if len(matched)!=1:continue
        row=matched[0]
        fee={'electricity':'electricity_fee','water':'water_fee','hot_water':'hot_water_fee','heat':'heat_fee','gas':'gas_fee'}[group]
        if row.get('amount') is not None:energy[fee]=row['amount']
        usage=row.get('usage');unit=clean_name(row.get('unit'))
        if usage is not None:
            if group=='electricity' and unit in ('kwh','㎾h'):energy[group]=usage
            elif group in ('water','hot_water') and unit in ('m³','m3','㎥'):energy[group]=usage
            elif group in ('heat','gas') and row.get('unit'):
                energy[group]=usage;energy[group+'_unit' if group=='heat' else 'gas_unit']=row['unit']
    matched=[r for r in rows if clean_name(r.get('name'))=='장기수선충당금' and 'amount' in r]
    if len(matched)==1:billing['reserve_fund']=matched[0]['amount']
    return billing,energy

def item_rows(data):
    out=[]
    for r in obj(data).get('detail') or []:
        if not isinstance(r,dict):continue
        vals={}
        for dest,key in dict(name='itemName',code='itemNo',amount='fee',usage='usage',unit='unit',change='increase').items():
            if dest=='code' and isinstance(r.get(key),int):v=str(r[key])
            else:v=convert(r.get(key),GROUPS['items'][1][dest][1])
            if v is not None:vals[dest]=v
        if 'name' in vals and any(k in vals for k in ('amount','usage','change')):out.append(vals)
    return out
def merge_summary(db,month,group,fields,checked):
    if not month or not fields:return
    report=db.setdefault('manual_reports',{}).setdefault(month,{}).setdefault(group,{})
    meta=db.setdefault('report_sources',{}).setdefault(month,{}).setdefault(group,{})
    for k,v in fields.items():
        if k not in report or meta.get(k)==SOURCE:
            report[k]=v;meta[k]=SOURCE
    db.setdefault('report_synced',{})[month]=checked
def merge_rows(db,month,group,rows,checked):
    if not rows:return
    ledger=db.setdefault('combined_records',{}).setdefault(month,{}).setdefault(group,{})
    for row in rows:
        try:
            _,staged,_=prepare({'version':1,'source':SOURCE,'months':[{'month':month,'rows':{group:[row]}}]})
            values=staged[0][2][group]
            for key,value in values.items():
                if key not in ledger and sum(len(tbl) for groups in db.get('combined_records',{}).values() for tbl in groups.values())>=1800:continue
                if key not in ledger or ledger[key].get('source')==SOURCE:
                    ledger[key]=dict(value,source=SOURCE,recorded=checked)
        except (ValueError,TypeError,KeyError):continue

def parking_rows(visits,month,checked):
    out=[]
    for v in visits:
        if str(v.get('date',''))[:7]!=month:continue
        d=obj(v.get('detail'));entry=stamp(d.get('carInDate'));exit=stamp(d.get('carOutDate'))
        limit=checked[:16].replace(' ','T')
        if (entry and entry>limit) or (exit and exit>limit) or (entry and exit and exit<entry):continue
        status='출차 확인' if exit else '입차 확인' if entry else '예약 확인'
        if not v.get('canCancel') and not entry and not exit:status='미확인'
        row=dict(car=v.get('car'),date=v['date'],status=status)
        if v.get('id'):row['slot']=str(v['id'])[:60]
        if entry:row['entry']=entry
        if exit:row['exit']=exit
        for k,source in [('parked','parkedTimeLong'),('discount','discountTime'),('charged','calcTime')]:
            val=convert(d.get(source),'count')
            if val is None and k=='parked':val=convert(d.get('parkedTime'),'count')
            if val is not None:row[k]=val
        if isinstance(v.get('kind'),str) and v['kind']:row['type']=v['kind'][:60]
        out.append(row)
    return out

def fill_cache(db,checked):
    for m,b in db.get('fees',{}).items():
        if b.get('source')!=SOURCE and b.get('source')!='아파트아이':continue
        n=convert(b.get('total'),'money')
        if n is not None:merge_summary(db,m,'billing',{'bill_total':n},checked)
        rows=[dict(name=k,amount=v) for k,v in b.get('items',{}).items() if convert(v,'money') is not None]
        merge_rows(db,m,'items',rows,checked)
        bill,energy=detail_values(rows);merge_summary(db,m,'billing',bill,checked);merge_summary(db,m,'energy',energy,checked)
        prior=db.get('fees',{}).get((dt.date.fromisoformat(m+'-01')-dt.timedelta(days=1)).isoformat()[:7],{})
        if prior.get('source') in (SOURCE,'아파트아이') and convert(prior.get('total'),'money') is not None:
            merge_summary(db,m,'billing',{'previous_total':prior['total']},checked)
    m=db.get('visitMonth')
    if m:
        rows=parking_rows(db.get('visits',[]),m,checked)
        merge_rows(db,m,'visits',rows,checked)
        r=re.fullmatch(r'(\d+)시간\s*(\d+)분',db.get('remaining',''))
        if r:merge_summary(db,m,'parking',{'remaining':int(r[1])*60+int(r[2])},checked)
    for row in db.get('paymentHistory',[]):
        if row.get('month') and row.get('state')=='완료':
            m=row['month']; fields={}
            if 'amount' in row:fields['paid_amount']=row['amount']
            value=day(row.get('paidDate'))
            if value:fields['paid_date']=value
            merge_summary(db,m,'billing',fields,checked)

POLICY_FIELDS={'remaining':'remainTime','parked':'parkedTime','expected_fee':'expectedParkingFee','base_minutes':'basedMinutes','base_fee':'basedMinutesFare','reservable':'isReservable','enabled':'serviceYn','reservations':'isReservation','saturday':'exSatUseYn','sunday':'exSunUseYn','holiday':'exHolidayUseYn'}
def parking_snapshot(db,month,visits,remaining,policy,now,update_records=True):
    checked=now().strftime('%Y-%m-%d %H:%M KST')
    db.setdefault('parking_months',{})[month]=dict(visits=visits,remaining=remaining,policy=policy,last=checked)
    db.update(visits=visits,visitMonth=month,remaining=remaining,last=now().strftime('%m.%d %H:%M'),policy=policy)
    if update_records:
        rows=parking_rows(visits,month,checked)
        p=map_fields('parking',policy,POLICY_FIELDS)
        if any(x['status']=='입차 확인' for x in rows):p['active']=True
        elif rows and all(x['status']=='출차 확인' for x in rows):p['active']=False
        merge_summary(db,month,'parking',p,checked)
        # The snapshot is authoritative for current visits. Do not erase archived observations.
        merge_rows(db,month,'visits',rows,checked)

def run(client,db,lock,save,now,today,halt,mode="billing"):
    checked=now().strftime('%Y-%m-%d %H:%M KST')
    current=str(today())[:7];status={}
    with lock:
        fill_cache(db,checked);db['reportSyncStatus']=status;save()
    def record(label,val):
        with lock:status[label]=val;save()
    def query(label,path,method='GET'):
        if status and halt.wait(random.uniform(12,18)):raise Issue('상세 정보 조회 중지')
        if halt.is_set():raise Issue('상세 정보 조회 중지')
        record(label,'요청')
        try:r=client.call(path,method=method)
        except Issue as ex:
            msg=str(ex)
            if re.fullmatch(r'조회 중단 · HTTP (400|404)',msg):
                record(label,msg);return {}
            record(label,'조회 중단');raise
        record(label,'응답 확인' if isinstance(r,dict) and r else '자료 없음')
        return obj(r)
    h=query('관리비 요약','/api/v2/manage/home')
    m=ym(h.get('billYm'))
    if m:
        b=map_fields('billing',h,{'bill_total':'monthFee','due_amount':'bfDueFee','previous_total':'bfMonthFee','autopay':'autoTransferYN'})
        due=h.get('paymentInformation')
        if isinstance(due,list) and due:
            b.update(map_fields('billing',due[0],{'due_date':'endDate'}))
        en=map_fields('energy',h.get('energyCondition'),{'own':'myFee','average':'avgFee','usage_vs_avg':'compAvg'})
        profile=map_fields('profile',h,{'area':'area'})
        with lock:
            merge_summary(db,m,'billing',b,checked);merge_summary(db,m,'energy',en,checked);merge_summary(db,current,'profile',profile,checked)
            if 'bill_total' in b and m<=current and db.get('fees',{}).get(m,{}).get('source')!='직접 입력':
                row=db.setdefault('fees',{}).setdefault(m,dict(items={}))
                row.update(total=b['bill_total'],source='아파트아이');db['updated']=now().strftime('%m.%d %H:%M')
            save()
    d=query('관리비 상세','/v3/api/management-fee/history')
    dm=ym(d.get('billYm'))
    if dm:
        rows=item_rows(d)
        b,energy=detail_values(rows)
        b.update(map_fields('billing',d,{'bill_total':'monthFee','paid':'paymentCompleted'}))
        b.update(map_fields('billing',d.get('discount'),{'discount':'discountFee'}))
        with lock:
            merge_summary(db,dm,'billing',b,checked);merge_summary(db,dm,'energy',energy,checked);merge_rows(db,dm,'items',rows,checked)
            if dm<=current and db.get('fees',{}).get(dm,{}).get('source')!='직접 입력':
                existing=db.get('fees',{}).get(dm)
                if 'bill_total' in b or existing and 'total' in existing:
                    existing=db.setdefault('fees',{}).setdefault(dm,dict(items={}))
                    if 'bill_total' in b:existing['total']=b['bill_total']
                    if rows:existing['items']={r['name']:r['amount'] for r in rows if 'amount' in r}
                    existing['source']='아파트아이';db['updated']=now().strftime('%m.%d %H:%M')
            save()
    n=query('다음 청구·캐시','/api/v2/manage/payment-next')
    a=map_fields('billing',n,{'next_bill':'nextBillYm','cash':'myCash','coupons':'couponCnt'})
    with lock:merge_summary(db,current,'billing',a,checked);save()
    n=query('자동할인','/api/v2/manage/auto-discount')
    with lock:merge_summary(db,current,'billing',map_fields('billing',n,{'discount_month':'schBillYm'}),checked);save()
    if mode=="billing":return
    n=query('에너지 상세','/api/v2/manage/energy')
    # The no-month endpoint is an observation of the current service state.
    # Use an explicit returned billing month if supplied. Otherwise only fill
    # the current observation month; never attribute a value to a past bill.
    em=ym(n.get('billYm')) or current
    e={}
    for source,name,fee,validunits in [('electric','electricity','electricity_fee',('kwh','㎾h')),('water','water','water_fee',('m³','m3','㎥')),('hotwater','hot_water','hot_water_fee',('m³','m3','㎥')),('heat','heat','heat_fee',()),('gas','gas','gas_fee',())]:
        row=obj(obj(n.get('energy')).get(source))
        e.update(map_fields('energy',row,{fee:'fee'}))
        unit=clean_name(row.get('unit'))
        if validunits and unit in validunits or not validunits and unit:
            e.update(map_fields('energy',row,{name:'use'}))
        if name in ('heat','gas'):e.update(map_fields('energy',row,{name+'_unit':'unit'}))
    with lock:merge_summary(db,em,'energy',e,checked);save()
    if halt.wait(random.uniform(12,18)):raise Issue('상세 정보 조회 중지')
    record('방문주차','요청')
    try:visits,remaining=client.parking(current.replace('-',''))
    except Issue as ex:
        record('방문주차','조회 중단')
        if not re.fullmatch(r'조회 중단 · HTTP (400|404)',str(ex)):raise
    else:
        p=map_fields('parking',client.policy,{'remaining':'remainTime','parked':'parkedTime','expected_fee':'expectedParkingFee','base_minutes':'basedMinutes','base_fee':'basedMinutesFare','reservable':'isReservable','enabled':'serviceYn','reservations':'isReservation','saturday':'exSatUseYn','sunday':'exSunUseYn','holiday':'exHolidayUseYn'})
        rows=parking_rows(visits,current,checked)
        if any(x['status']=='입차 확인' for x in rows):p['active']=True
        with lock:
            db.update(visits=visits,visitMonth=current,remaining=remaining,last=now().strftime('%m.%d %H:%M'),policy=client.policy)
            merge_summary(db,current,'parking',p,checked);merge_rows(db,current,'visits',rows,checked);save()
        record('방문주차','응답 확인')
    n=query('주차 이용 상태','/api/parking/v2/application/status','POST')
    with lock:merge_summary(db,current,'parking',map_fields('parking',n,{'operation':'isInOperationApt','applied':'isApplied'}),checked);save()
    n=query('단지 정보','/api/v2/user/information','POST')
    p={}
    for obj_ in [n,n.get('user'),n.get('apartment'),n.get('aptInfo')]:
        for key in ('aptName','aptNm','apartmentName','complexName','danjiName'):
            v=convert(obj(obj_).get(key),'text')
            if v:p.setdefault('complex',v)
        for key in ('aptCode','fixCode','FixCode'):
            v=obj(obj_).get(key)
            if isinstance(v,int):v=str(v)
            val=convert(v,'text')
            if val:p.setdefault('complex_code',val)
        p.update(map_fields('profile',obj_,{'electronic_bill':'electronicBill','area':'area'}))
    with lock:merge_summary(db,current,'profile',p,checked);save()
