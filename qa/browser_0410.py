"""Real TLS sign-in, shared database and admin-only access checks."""
import os, re, ssl, sys, tempfile, threading, uuid
from urllib.request import urlopen
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    os.environ['GC_DATA']=tmp
    os.environ['GC_LOCAL']='1'
    sys.path.insert(0,str(ROOT/'gilbert_collective'))
    import server as S
    S.init()
    item=S.register(dict(category='Storage tote',name='Networking cables'))
    old=S.family.admin(S.db,dict(op='invite',name='Existing iPhone'))['code']
    listener,ca=S.family.listener(S,'127.0.0.1',bind='127.0.0.1',port=0)
    url=f'https://127.0.0.1:{listener.server_port}/'
    # Verify TLS with the exact generated household CA; the browser test contexts
    # bypass only the runner's OS trust store, not the application's CSP.
    trusted=ssl.create_default_context(cadata=ssl.DER_cert_to_PEM_cert(ca.read_bytes()))
    with urlopen(url,context=trusted,timeout=10) as response:
        assert response.status==200 and b'The Gilbert Collective' in response.read()
    S.FAMILY_URL=url
    S.FAMILY_CA=ca
    admin=S.ThreadingHTTPServer(('127.0.0.1',0),S.Handler)
    threading.Thread(target=admin.serve_forever,daemon=True).start()
    admin_url=f'http://127.0.0.1:{admin.server_port}/'
    with sync_playwright() as pw:
        browser=pw.chromium.launch(args=['--no-sandbox','--disable-dev-shm-usage'])
        a=browser.new_context(ignore_https_errors=True,viewport={'width':1440,'height':900})
        phone=browser.new_context(ignore_https_errors=True,viewport={'width':430,'height':890})
        laptop=browser.new_context(ignore_https_errors=True,viewport={'width':1440,'height':900})
        # Existing phone pairing is preserved; only the new browser needs its own code.
        hdr={'X-Family':'1','Content-Type':'application/json','Origin':url.rstrip('/')}
        assert phone.request.post(url+'join',headers=hdr,data={'code':old}).ok
        p=phone.new_page();p.goto(url)
        expect(p.locator('#count')).to_have_text('1')
        expect(p.locator('body')).to_have_attribute('data-family','1')
        admin_page=a.new_page();admin_page.goto(admin_url)
        expect(admin_page.locator('#count')).to_have_text('1')
        admin_page.locator('#familyBrowserAccess').click()
        admin_page.locator('#openFamilyBrowser').wait_for()
        assert admin_page.locator('#openFamilyBrowser').get_attribute('href')==url
        assert admin_page.locator('#familyAddress').input_value()==url
        assert a.request.get(admin_url+'api/family-cert').ok
        admin_page.fill('#memberName','Kyra - laptop')
        admin_page.click('#memberPair')
        expect(admin_page.locator('#inviteResult')).to_have_text(re.compile(r'^[A-Za-z0-9_-]{24}
        code=admin_page.locator('#inviteResult').inner_text()
        b=laptop.new_page();errors=[];b.on('pageerror',lambda e:errors.append(str(e)))
        b.goto(url)
        assert b.title()=='The Gilbert Collective'
        assert b.get_by_role('heading',name='Welcome').is_visible()
        assert laptop.request.get(url+'api/state').status==401
        assert laptop.request.get(url+'workspace.js').status==401
        b.fill('#code','not a valid invitation')
        b.click('#pair')
        b.get_by_text('Invite invalid or expired').wait_for()
        b.fill('#code',code)
        b.click('#pair')
        expect(b.locator('#count')).to_have_text('1')
        expect(b.locator('body')).to_have_attribute('data-family','1')
        assert not b.locator('#familyBrowserAccess').is_visible()
        assert not b.locator('[data-view=settings]').is_visible()
        assert laptop.request.get(url+'api/backup').status==404
        assert laptop.request.post(url+'api/family',headers=hdr,data={'op':'list'}).status==404
        assert laptop.request.post(url+'join',headers=hdr,data={'code':code}).status==401
        b.fill('#globalSearch','Networking')
        b.locator('#globalSearch').press('Enter')
        expect(b.locator('#resultCount')).to_have_text('1 items')
        expect(b.locator('#items')).to_contain_text('Networking cables')
        r=laptop.request.post(url+'api/register',headers=hdr,data={'category':'Storage tote','name':'Added from laptop','request':str(uuid.uuid4())})
        assert r.ok,r.text()
        assert len(phone.request.get(url+'api/state').json()['items'])==2
        assert len(a.request.get(admin_url+'api/state').json()['items'])==2
        # Both browser contexts keep separate sessions; revoke laptop only.
        S.family.admin(S.db,dict(op='revoke',name='Kyra - laptop'))
        assert laptop.request.get(url+'api/state').status==401
        assert phone.request.get(url+'api/state').ok
        b.reload();b.get_by_role('heading',name='Welcome').wait_for()
        assert not errors,errors
        print('PASS: HA browser launcher/address and invitation; invalid/one-use codes; desktop sign-in; existing mobile pairing; shared records; privilege isolation and independent revocation')
        browser.close()
    admin.shutdown();admin.server_close();listener.shutdown();listener.server_close()
))
        code=admin_page.locator('#inviteResult').inner_text()
        b=laptop.new_page();errors=[];b.on('pageerror',lambda e:errors.append(str(e)))
        b.goto(url)
        assert b.title()=='The Gilbert Collective'
        assert b.get_by_role('heading',name='Welcome').is_visible()
        assert laptop.request.get(url+'api/state').status==401
        assert laptop.request.get(url+'workspace.js').status==401
        b.fill('#code','not a valid invitation')
        b.click('#pair')
        b.get_by_text('Invite invalid or expired').wait_for()
        b.fill('#code',code)
        b.click('#pair')
        b.wait_for_function("typeof state!=='undefined'&&state.items.length===1")
        assert b.evaluate('familyMode')
        assert not b.locator('#familyBrowserAccess').is_visible()
        assert not b.locator('[data-view=settings]').is_visible()
        assert laptop.request.get(url+'api/backup').status==404
        assert laptop.request.post(url+'api/family',headers=hdr,data={'op':'list'}).status==404
        assert laptop.request.post(url+'join',headers=hdr,data={'code':code}).status==401
        b.fill('#globalSearch','Networking')
        b.locator('#globalSearch').press('Enter')
        assert b.locator('#resultCount').inner_text()=='1 items'
        r=laptop.request.post(url+'api/register',headers=hdr,data={'category':'Storage tote','name':'Added from laptop','request':str(uuid.uuid4())})
        assert r.ok,r.text()
        assert len(phone.request.get(url+'api/state').json()['items'])==2
        assert len(a.request.get(admin_url+'api/state').json()['items'])==2
        # Both browser contexts keep separate sessions; revoke laptop only.
        S.family.admin(S.db,dict(op='revoke',name='Kyra - laptop'))
        assert laptop.request.get(url+'api/state').status==401
        assert phone.request.get(url+'api/state').ok
        b.reload();b.get_by_role('heading',name='Welcome').wait_for()
        assert not errors,errors
        print('PASS: HA browser launcher/address and invitation; invalid/one-use codes; desktop sign-in; existing mobile pairing; shared records; privilege isolation and independent revocation')
        browser.close()
    admin.shutdown();admin.server_close();listener.shutdown();listener.server_close()
