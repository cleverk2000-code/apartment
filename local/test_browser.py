from playwright.sync_api import sync_playwright
with sync_playwright() as w:
 b=w.chromium.launch(channel='chrome',args=['--no-sandbox'])
 p=b.new_page(viewport={'width':380,'height':820});p.set_default_timeout(2500)
 errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
 p.goto('http://127.0.0.1:8099');p.wait_for_selector('nav button')
 for i in range(4):
  p.locator('nav button').nth(i).click()
  print(i,p.evaluate('document.body.scrollWidth'),p.locator('h2').first.inner_text())
  if i==1:
   p.fill('#car','00가0000');p.fill('#phone','01000000000');p.get_by_text('대기열에 추가').click();p.wait_for_timeout(300);print(p.locator('#status').inner_text())
 p.locator("nav button").nth(1).click()
 p.evaluate("""d.connected=true;d.visits=[{car:'00가0000',date:d.today,id:'T1',canCancel:true}];render()""")
 p.locator('.cancel').check()
 p.get_by_text('선택 예약 취소').click()
 assert '00가0000' in p.locator('dialog').inner_text()
 p.get_by_text('닫기',exact=True).click()
 p.fill('#car','00가0000');p.fill('#phone','01000000000')
 p.get_by_text('일괄 예약',exact=True).click()
 assert '00가0000' in p.locator('dialog').inner_text()
 p.get_by_text('닫기',exact=True).click()
 print(p.evaluate('d.today'))
 assert not errors,errors
 assert p.evaluate('Object.keys(d.queue).length')==1
 b.close()
