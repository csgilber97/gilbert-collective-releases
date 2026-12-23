"""Browser regression against the actual admin HTTP server, with fake SMTP."""
import json, os, sys, tempfile, threading
from pathlib import Path
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    os.environ['GC_DATA']=tmp;os.environ['GC_LOCAL']='1'
    sys.path.insert(0,str(ROOT/'gilbert_collective'))
    import server as S
    S.init()
    S.register(dict(category='Storage tote',name='Mice and webcams'))
    secret='mock-password-not-in-browser'
    (Path(tmp)/'options.json').write_text(json.dumps(dict(request_smtp_host='smtp.gmail.com',request_smtp_port=587,request_smtp_from='sender@example.com',request_smtp_user='sender@example.com',request_smtp_password=secret)))
    class SMTP:
        def starttls(self,context):assert context.check_hostname
        def login(self,user,password):assert user=='sender@example.com' and password==secret
        def send_message(self,msg):assert str(msg['To'])=='sender@example.com';return {}
        def quit(self):pass
        def close(self):pass
    admin=S.ThreadingHTTPServer(('127.0.0.1',0),S.Handler)
    threading.Thread(target=admin.serve_forever,daemon=True).start()
    url=f'http://127.0.0.1:{admin.server_port}/'
    with patch.object(S.requests_center.smtplib,'SMTP',return_value=SMTP()) as smtp, sync_playwright() as pw:
        browser=pw.chromium.launch(args=['--no-sandbox','--disable-dev-shm-usage'])
        p=browser.new_page()
        errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
        p.goto(url);expect(p.locator('#count')).to_have_text('1')
        p.locator('#requestsNav').click()
        p.get_by_role('button',name='Email diagnostics',exact=True).click()
        expect(p.get_by_text('smtp.gmail.com : 587',exact=False)).to_be_visible()
        p.get_by_role('button',name='Test SMTP connection').click()
        expect(p.get_by_text('Test passed.',exact=True)).to_be_visible()
        p.get_by_role('button',name='Test authentication').click()
        expect(p.get_by_text('Passed: authentication',exact=True)).to_be_visible()
        p.on('dialog',lambda d:d.accept())
        p.get_by_role('button',name='Send test email').click()
        expect(p.get_by_text('Test passed.',exact=True)).to_be_visible()
        assert smtp.call_count==3
        assert secret not in p.content()
        p.get_by_role('button',name='Back to requests').click()
        expect(p.get_by_text('No requests here yet.')).to_be_visible()
        assert not errors,errors
        browser.close()
    admin.shutdown();admin.server_close()
print('PASS: actual browser admin email diagnostics, connection/authentication/send, no added request and no password in UI')
