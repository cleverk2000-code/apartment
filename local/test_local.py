import os,tempfile,datetime as dt
with tempfile.TemporaryDirectory() as tmp:
 os.environ['APPDATA']=tmp
 import server as s
 s.today=lambda:dt.date(2027,1,1)
 v=dict(name='예시',car='00가0000',phone='01000000000',days=[1,2,3,4,5])
 assert len(s.months())==24
 s.act(dict(v,action="rule"))
 s.today=lambda:dt.date(2027,2,1)
 s.monthrun(s.today());s.monthrun(s.today())
 assert len(s.db['queue'])==20
 s.act(dict(v,action="plan",start="2027-02-01",end="2027-02-28"))
 assert len(s.db['queue'])==20
 s.act(dict(action='import',csv='월,총액,수도료\n2027-01,321000,10000'))
 assert s.importrows(s.csvdata())[0][1]['items']['수도료']==10000
 s.client.call=lambda url:{'billYm':'202701','monthFee':321000} if 'home' in url else {'detail':[dict(itemName='수도료',fee=10000)]}
 assert s.client.fees('2027-01')['items']=={'수도료':10000}
 s.client.call=lambda url:{'remainTime':125,'carListResDtoList':[]}
 assert s.client.parking('202701')==([], '2시간 05분')
 s.db['pending']=['필수 항목 테스트']
 s.act(dict(action='change',labels=s.db['pending'],remember=True))
 assert ['필수 항목 테스트'] in s.db['terms']
 assert 'login_data' not in s.state()
 print('ok')
