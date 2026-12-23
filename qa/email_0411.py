"""SMTP classification, migration, privacy, and durable outbox regression."""
import contextlib
import json
import smtplib
import socket
import sqlite3
import ssl
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch
from email.message import EmailMessage

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'gilbert_collective'))
import requests_center as R

SECRET='secret-app-password-for-tests'
CFG=('smtp.gmail.com',587,'sender@example.com','sender@example.com',SECRET)
PERSON='Dad'
MESSAGE=EmailMessage()
MESSAGE['From']=CFG[2];MESSAGE['To']='dad@example.com';MESSAGE['Subject']='Test'
MESSAGE.set_content('Example')

class SMTP:
    def __init__(self,fail=None,quit_fail=False):
        self.fail=fail;self.quit_fail=quit_fail;self.calls=[]
    def starttls(self,context):
        assert context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname
        self.calls.append('tls')
        if self.fail and self.fail[0]=='tls':raise self.fail[1]
    def login(self,user,password):
        assert user==CFG[3] and password==SECRET
        self.calls.append('auth')
        if self.fail and self.fail[0]=='auth':raise self.fail[1]
    def send_message(self,msg):
        self.calls.append(('send',str(msg['To'])))
        if self.fail and self.fail[0]=='send':raise self.fail[1]
        return {}
    def quit(self):
        self.calls.append('quit')
        if self.quit_fail:raise smtplib.SMTPServerDisconnected('closed')
    def close(self):self.calls.append('close')

def run(fail=None,mode='send',port=587,quit_fail=False):
    smtp=SMTP(fail,quit_fail)
    with patch.object(R.smtplib,'SMTP',return_value=smtp) as plain,patch.object(R.smtplib,'SMTP_SSL',return_value=smtp) as tls:
        if fail and fail[0]=='connect':
            (tls if port==465 else plain).side_effect=fail[1]
        result=R.smtp_execute((CFG[0],port,*CFG[2:]),mode=mode,message=MESSAGE)
        assert (tls if port==465 else plain).called
        if port==465 and tls.call_args:
            ctx=tls.call_args.kwargs['context'];assert ctx.verify_mode==ssl.CERT_REQUIRED and ctx.check_hostname
        assert SECRET not in json.dumps(result)
        return result,smtp.calls

for exc,expected in [(socket.gaierror('unknown '+SECRET),'DNS'),(TimeoutError(SECRET),'timed out'),(ConnectionRefusedError(SECRET),'refused')]:
    result,calls=run(('connect',exc))
    assert result['state']=='failed' and expected in result['detail'] and not calls
result,calls=run(('tls',ssl.SSLCertVerificationError(SECRET)))
assert result['state']=='failed' and 'certificate verification' in result['detail'] and 'auth' not in calls
result,calls=run(('auth',smtplib.SMTPAuthenticationError(535,SECRET.encode())))
assert result['state']=='failed' and 'SMTP 535' in result['detail'] and not any(isinstance(x,tuple) for x in calls)
result,calls=run(('send',smtplib.SMTPDataError(554,SECRET.encode())))
assert result['state']=='failed' and 'SMTP 554' in result['detail']
result,calls=run(('send',smtplib.SMTPRecipientsRefused({'dad@example.com':(550,SECRET.encode())})))
assert result['state']=='failed' and 'refused the recipient' in result['detail'] and 'dad@example.com' not in result['detail']
result,calls=run(('send',smtplib.SMTPServerDisconnected(SECRET)))
assert result['state']=='review' and 'Delivery was not confirmed' in result['detail']
result,calls=run(quit_fail=True)
assert result['state']=='sent' and result['ok'] and 'close' in calls
for port in (465,587):
    result,calls=run(mode='connection',port=port);assert result['ok'] and 'auth' not in calls and not any(isinstance(x,tuple) for x in calls)
    result,calls=run(mode='auth',port=port);assert result['ok'] and 'auth' in calls and not any(isinstance(x,tuple) for x in calls)
print('PASS: TLS, DNS, timeout, authentication rejection, recipient/data refusals, uncertainty, failed QUIT, both ports, no secret leaks')

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    @contextlib.contextmanager
    def db():
        c=sqlite3.connect(root/'db.sqlite');c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON')
        try:yield c;c.commit()
        except:c.rollback();raise
        finally:c.close()
    with db() as c:
        c.executescript("""CREATE TABLE items(id TEXT PRIMARY KEY,name TEXT,location TEXT,category TEXT);
        INSERT INTO items VALUES('TOTE-036','Mice and Webcams',NULL,'Storage tote');
        CREATE TABLE gc_people(id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
        INSERT INTO gc_people VALUES('p1','Bradann','bradann@example.com',1),('p2','Dad','dad@example.com',1);
        CREATE TABLE gc_requests(id TEXT PRIMARY KEY,item TEXT NOT NULL,item_name TEXT NOT NULL,location TEXT NOT NULL,requester TEXT NOT NULL,recipient TEXT NOT NULL,requester_name TEXT NOT NULL,recipient_name TEXT NOT NULL,recipient_email TEXT NOT NULL,scope TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL,status TEXT NOT NULL,email_state TEXT NOT NULL);
        INSERT INTO gc_requests VALUES('legacy','TOTE-036','Mice and Webcams','','p1','p2','Bradann','Dad','dad@example.com','Entire tote','Stored note','2026-12-23','2026-12-23','pending','review');
        INSERT INTO gc_requests VALUES('interrupted','TOTE-036','Mice and Webcams','','p1','p2','Bradann','Dad','dad@example.com','Entire tote','','2026-12-23','2026-12-23','pending','sending');""")
    R.init(db);R.init(db)
    result=R.dispatch(db,root,{'op':'list'},True)
    assert not result['mail_ready'] and result['mail_config']=={'configured':False}
    assert len(result['requests'])==2
    assert next(r for r in result['requests'] if r['id']=='legacy')['note']=='Stored note'
    assert next(r for r in result['requests'] if r['id']=='interrupted')['email_state']=='review'
    assert R.dispatch(db,root,{'op':'mail_test_auth'},True)['state']=='not_configured'
    (root/'options.json').write_text(json.dumps(dict(request_smtp_host=CFG[0],request_smtp_port=CFG[1],request_smtp_from=CFG[2],request_smtp_user=CFG[3],request_smtp_password=SECRET)))
    for op in ['mail_test_connection','mail_test_auth','mail_test_send']:
        try:R.dispatch(db,root,{'op':op},False)
        except ValueError:pass
        else:raise AssertionError('Non-admin diagnostic permitted')
    smtp=SMTP()
    with patch.object(R.smtplib,'SMTP',return_value=smtp):
        assert R.dispatch(db,root,{'op':'mail_test_connection'},True)['ok']
        assert R.dispatch(db,root,{'op':'mail_test_auth'},True)['ok']
        assert R.dispatch(db,root,{'op':'mail_test_send','person':'p2'},True)['ok']
        assert R.dispatch(db,root,{'op':'mail_test_send'},True)['ok']
        assert ('send','dad@example.com') in smtp.calls and ('send',CFG[2]) in smtp.calls
        try:R.dispatch(db,root,{'op':'mail_test_send','person':'wrong'},True)
        except ValueError:pass
        else:raise AssertionError('Invalid recipient permitted')
    assert len(R.dispatch(db,root,{'op':'list'},True)['requests'])==2
    request=dict(op='create',id=str(uuid.uuid4()),item='TOTE-036',requester='p1',recipient='p2',scope='Entire tote',note='Keep this note')
    assert R.dispatch(db,root,request)['email_state']=='queued'
    with patch.object(R.smtplib,'SMTP',side_effect=TimeoutError(SECRET)):
        assert R.send_one(db,root)
        assert not R.send_one(db,root)
    listing=R.dispatch(db,root,{'op':'list'},True)
    failed=next(r for r in listing['requests'] if r['id']==request['id'])
    assert failed['email_state']=='failed' and 'timed out' in failed['email_detail'] and failed['email_attempted']
    assert SECRET not in json.dumps(listing)
    family=R.dispatch(db,root,{'op':'list'},False)
    assert 'mail_config' not in family and all('email_detail' not in r and 'email_attempted' not in r for r in family['requests'])
    R.dispatch(db,root,{'op':'retry','id':request['id']},True)
    with patch.object(R.smtplib,'SMTP',return_value=SMTP(quit_fail=True)):
        assert R.send_one(db,root)
        assert not R.send_one(db,root)
    assert R.dispatch(db,root,request)['email_state']=='sent'
    listing=R.dispatch(db,root,{'op':'list'},True)
    assert len(listing['requests'])==3 and next(r for r in listing['requests'] if r['id']==request['id'])['note']=='Keep this note'
    assert next(r for r in listing['requests'] if r['id']=='legacy')['email_state']=='review'
    print('PASS: additive migration and interrupted send recovery, admin-only tests, restricted recipients, no new request from tests, durable error and timestamp, retry and deduplication, no private data to family')
