"""Read-only local + remote index search and browser navigation regression."""
import json,os,sqlite3,sys,tempfile,uuid,hashlib
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
VER=ROOT/'windows/updates/0.4.10'
sys.path.insert(0,str(VER))
from Gilbert_Collective import Workspace
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);w=Workspace.__new__(Workspace)
 w.indexes=root/'index';w.remote=root/'remote';w.indexes.mkdir();w.remote.mkdir()
 def make(where,asset,letter,pc,created,rows):
  sid=str(uuid.uuid4());p=where/(asset+'-'+sid)
  counts={k:sum(1 for x in rows if x[1]==k) for k in ('folders','photos','videos','documents','other')}
  counts['folders']=sum(x[1]=='folder' for x in rows);counts['errors']=1
  r=dict(scan_id=sid,asset_id=asset,volume_letter=letter,scanned_on_pc=pc,created=created,model='Test disk',counts=counts)
  p.with_suffix('.json').write_text(json.dumps(r))
  with sqlite3.connect(p.with_suffix('.sqlite3')) as db:
   db.execute('CREATE TABLE entries(path TEXT PRIMARY KEY,kind TEXT,size INTEGER,modified REAL,category TEXT)')
   db.execute('CREATE TABLE errors(path TEXT,message TEXT)')
   db.executemany('INSERT INTO entries VALUES(?,?,?,?,?)',[(p,'folder' if k=='folder' else 'file',None if k=='folder' else 10,0,None if k=='folder' else k) for p,k in rows])
   db.execute('INSERT INTO errors VALUES(?,?)',(letter+r':\test error','Permission denied'))
  return r
 old=make(w.indexes,'HD-001','D','PC-001','2026-12-01',[(r'D:\old\archive.pdf','documents')])
 a=make(w.indexes,'HD-001','D','PC-001','2026-12-22',[(r'D:\folder','folder'),(r'D:\folder\find me.pdf','documents'),(r'D:\folder\100%_literal.pdf','documents'),(r'D:\same.jpg','photos')]+[(f'D:\\find {i:03d}.pdf','documents') for i in range(205)])
 b=make(w.remote,'HD-002','D','PC-002','2026-12-22',[(r'D:\find me.pdf','documents'),(r'D:\same.jpg','photos')])
 c=make(w.remote,'HD-002','E','PC-002','2026-12-22',[(r'E:\find extra.pdf','documents')])
 before={p:hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*.sqlite3')}
 assert not w.files_all(query='archive.pdf')['rows']
 assert w.files(old['scan_id'],query='archive.pdf')[0]['asset_id']=='HD-001'
 r=w.files_all('documents','find');q=w.files_all('documents','find',200)
 assert r['has_more'] and not q['has_more'] and len(r['rows'])==200 and len(q['rows'])==8
 assert {x['asset_id'] for x in r['rows']+q['rows']}=={'HD-001','HD-002'}
 assert len({(x['scan_id'],x['path']) for x in r['rows']+q['rows']})==208
 assert len(w.files_all('all','%_')['rows'])==1
 assert len(w.files_all('errors','test error')['rows'])==3
 assert len(w.files_all('photos')['rows'])==2
 assert len(w.files(a['scan_id'],folder=r'D:\folder'))==2
 assert all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in before.items())
 print('PASS: latest local/remote indexes, historical selection, same-letter different drives, multi-volume, literal search, paging, categories, folders, read-only data')
 with sync_playwright() as pw:
  browser=pw.chromium.launch(executable_path=os.environ.get('GC_CHROME') or (None if os.name=='nt' else '/usr/bin/chromium'),args=['--no-sandbox','--disable-dev-shm-usage'])
  page=browser.new_page(viewport={'width':1450,'height':950})
  errors=[];page.on('pageerror',lambda e:(errors.append(str(e)),print('PAGE ERROR:',e,flush=True)))
  calls=[]; request_calls=[]; shared_requests=[]
  asset=dict(id="TOTE-029",name="Test tote",category="Storage tote",contents="Video adapters",location="LOC-001",photo_refs=[])
  fresh=dict(asset,revision=7)
  def bridge(k,args):
   if k=='family_requests':
    d=args[0];request_calls.append(d)
    if d['op']=='list':return {'people':[{'id':'p1','name':'Chris','active':1},{'id':'p2','name':'Kyra','active':1}],'requests':shared_requests,'admin':True,'mail_ready':True,'locations':[],'owners':[]}
    if d['op']=='context':return {'item':d['item'],'name':'Test tote','location':'Test shelf','owner':'p2'}
    if d['op']=='create':
     shared_requests.append(dict(d,item_name='Test tote',requester_name='Chris',recipient_name='Kyra',status='pending',location='Test shelf',created='2026-12-23',email_state='queued'))
     return {'email_state':'queued'}
   if k=='settings':return {'paired':True,'pc_id':'PC-001'}
   if k in ('inventory','inventory_cached'):return {'items':[{'id':'HD-001','name':'Drive 1','category':'Hard drive','location':'LOC-001'},{'id':'LOC-001','name':'Test shelf','category':'Location'},asset], 'categories':['Hard drive','Storage tote','Location']}
   if k=='item_cached':return None
   if k=='item':return {'item':fresh,'photos':[],'drive_scans':[]}
   if k=='catalogs':return w.catalogs()
   if k=='sync_status':return {'rows':[]}
   if k=='files':return w.files(*args)
   if k=='files_all':return w.files_all(*args)
   if k=='preview_batch':calls.append(args);return [{'path':p,'state':'offline'} for p in args[1]]
   return {}
  page.expose_function('bridge',bridge)
  page.add_init_script("window.pywebview={api:new Proxy({}, {get:(_,k)=>async(...args)=>{if(k==='item')await new Promise(r=>setTimeout(r,2500));return bridge(k,args)}})};window.addEventListener('DOMContentLoaded',()=>window.dispatchEvent(new Event('pywebviewready')));")
  page.goto((VER/'workspace.html').as_uri())
  page.wait_for_function('catalogs.length===4')
  page.evaluate("go('files')")
  page.wait_for_selector('#frows tr')
  assert page.locator('#catalogselect').input_value()=='all'
  page.fill('#query','find');page.locator('#query').press('Enter')
  page.wait_for_function("document.querySelector('#fpage').textContent==='1–200'")
  assert page.locator('#frows tr').count()==200
  page.click('#fnext');page.wait_for_function("document.querySelector('#fpage').textContent==='201–208'")
  assert page.locator('#frows').inner_text().count('HD-002')==2
  assert page.locator('#fnext').is_disabled()
  page.select_option('#catalogselect',b['scan_id'])
  page.wait_for_function("document.querySelector('#fpage').textContent==='1–1'")
  assert 'find me.pdf' in page.locator('#frows').inner_text()
  page.select_option('#catalogselect','all');page.fill('#query','folder');page.locator('#query').press('Enter')
  page.wait_for_selector('#frows tr');page.locator('#frows tr').filter(has_text='folder').first.dblclick()
  page.wait_for_function("selectedCatalog!=='all'&&folder!==''")
  assert page.locator('#catalogselect').input_value()==a['scan_id']
  page.click('#fileBack')
  assert page.locator('#catalogselect').input_value()=='all'
  assert page.locator('#query').input_value()=='folder'
  page.click('#fileForward')
  assert page.locator('#catalogselect').input_value()==a['scan_id']
  assert page.evaluate("folder!==''")
  print('PASS: File Explorer history restores scope, search and folder')
  page.select_option('#catalogselect','all');page.fill('#query','same.jpg');page.locator('#query').press('Enter');page.get_by_role('button',name='Photos 2').click()
  page.evaluate("photoView('gallery')")
  page.wait_for_function("document.querySelectorAll('.photo-tile').length===2")
  page.locator('.photo-tile').first.dblclick()
  page.wait_for_selector('#largePhoto')
  assert any(x[0]==a['scan_id'] for x in calls),calls
  page.evaluate("closeModal();go('inventory');void openItem('TOTE-029')")
  page.get_by_role('button',name='Edit item',exact=True).click(timeout=1000)
  page.wait_for_selector('#f-name',timeout=1000)
  assert page.locator('#f-name').input_value()=='Test tote'
  assert page.locator('#saveEdit').is_disabled()
  page.fill('#f-name','Draft preserved')
  page.wait_for_function("!document.querySelector('#saveEdit').disabled",timeout=6000)
  assert page.locator('#f-name').input_value()=='Draft preserved'
  assert page.evaluate("formData().revision")==7
  fresh['contents']='Changed on another PC'
  page.evaluate("go('inventory');void openItem('TOTE-029')")
  page.get_by_role('button',name='Edit item',exact=True).click(timeout=1000)
  page.wait_for_function("!document.querySelector('#editReload').hidden",timeout=6000)
  assert page.locator('#saveEdit').is_disabled()
  assert 'differs' in page.locator('#editStatus').inner_text()
  page.on('dialog',lambda d:d.accept())
  page.click('#editReload')
  assert page.locator('#f-contents').input_value()=='Changed on another PC'
  assert page.locator('#saveEdit').is_enabled()
  page.evaluate("go('overview')")
  page.fill('#globalSearch','Video adapters')
  page.locator('#globalSearch').press('Enter')
  assert page.locator('#isearch').input_value(timeout=5000)=='Video adapters',errors
  assert page.locator('#icat').input_value()==''
  assert page.locator('#igrid .asset').count()==1
  assert 'TOTE-029' in page.locator('#igrid').inner_text()
  page.evaluate('inventory()')
  assert page.locator('#isearch').input_value()=='Video adapters'
  page.locator('#igrid .asset').click()
  request=page.get_by_role('button',name='Request',exact=True)
  request.click(timeout=1000)
  dlg=page.locator('.gc-request-dialog')
  dlg.get_by_text('TOTE-029 · Test tote').wait_for()
  page.wait_for_timeout(2800)
  assert dlg.is_visible() and page.locator('#modal').inner_html()==''
  dlg.locator('select').nth(0).select_option('p1')
  dlg.locator('select').nth(1).select_option('p2')
  dlg.locator('textarea').fill('Need the video adapters')
  dlg.get_by_role('button',name='Send request').click()
  dlg.get_by_text('Request saved · email queued').wait_for()
  assert request_calls[-2]['item']=='TOTE-029' and request_calls[-2]['note']=='Need the video adapters'
  dlg.get_by_role('button',name='Close',exact=True).click()
  nav=page.locator('#requestsNav')
  assert nav.locator('svg').count()==1
  nav.click()
  dlg.get_by_text('Need the video adapters',exact=False).wait_for()
  assert 'active' in nav.get_attribute('class')
  dlg.get_by_role('button',name='Close',exact=True).click()
  page.wait_for_function("!document.querySelector('#requestsNav').classList.contains('active')")
  print('PASS: Windows Request opens before item refresh, survives refresh, submits correct ID and note, and shows shared request in icon navigation')
  meter=page.evaluate("""() => { const disk=items.find(x=>x.id==='HD-001');disk.latest_scan={created:'2026-12-23',volume_total_bytes:500100000000,volume_free_bytes:368300000000,counts:{}};const el=document.createElement('div');el.innerHTML=inventoryDriveSummary(disk.id);return [el.querySelector('[role=meter]').getAttribute('aria-valuenow'),el.textContent]; }""")
  assert meter[0]=='26.4' and '26.4% full' in meter[1] and '368.3 GB free' in meter[1],meter
  print('PASS: inventory disk meter represents occupied capacity')
  assert not errors,errors
  print('PASS: cached edit opens before slow live item call, retains draft, verifies revision, and blocks changed record')
  print('PASS: Chromium default all drives, search result source, next page, single drive, folder drill-down, and cross-drive photo gallery')
  browser.close()
