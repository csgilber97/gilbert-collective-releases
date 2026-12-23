"""Household requests; shared SQLite and a durable, explicit SMTP outbox."""
import datetime, json, re, smtplib, socket, ssl, time, uuid
from email.message import EmailMessage
from email.utils import formatdate

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')

def init(db):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS gc_people(id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS gc_location_owners(location TEXT PRIMARY KEY REFERENCES items(id),person TEXT NOT NULL REFERENCES gc_people(id));
        CREATE TABLE IF NOT EXISTS gc_requests(id TEXT PRIMARY KEY,item TEXT NOT NULL,item_name TEXT NOT NULL,location TEXT NOT NULL,requester TEXT NOT NULL REFERENCES gc_people(id),recipient TEXT NOT NULL REFERENCES gc_people(id),requester_name TEXT NOT NULL,recipient_name TEXT NOT NULL,recipient_email TEXT NOT NULL,scope TEXT NOT NULL,note TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL,status TEXT NOT NULL,email_state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS gc_request_events(id INTEGER PRIMARY KEY,request TEXT NOT NULL REFERENCES gc_requests(id),status TEXT NOT NULL,created TEXT NOT NULL);
        """)
        # Additive migration; preserve the existing request rows and event history.
        cols={r[1] for r in c.execute('PRAGMA table_info(gc_requests)')}
        if 'email_detail' not in cols:
            c.execute("ALTER TABLE gc_requests ADD COLUMN email_detail TEXT NOT NULL DEFAULT ''")
        if 'email_attempted' not in cols:
            c.execute("ALTER TABLE gc_requests ADD COLUMN email_attempted TEXT NOT NULL DEFAULT ''")
        c.execute("UPDATE gc_requests SET email_state='review', email_detail=? WHERE email_state='sending'",
                  ('Interrupted during delivery. Check the sender Sent folder and recipient inbox before retrying.',))

def clean(d,k,maxlen,required=False):
    v=d.get(k,'')
    if not isinstance(v,str) or len(v)>maxlen or (required and not v.strip()):
        raise ValueError('Invalid '+k)
    return v.strip()

def email_ok(v):
    return bool(re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",v)) and '\r' not in v and '\n' not in v

def options(root):
    try:
        data=json.loads((root/'options.json').read_text())
        host=str(data.get('request_smtp_host') or '').strip()
        sender=str(data.get('request_smtp_from') or '').strip()
        port=int(data.get('request_smtp_port') or 587)
        user=str(data.get('request_smtp_user') or '')
        password=str(data.get('request_smtp_password') or '')
        if host and email_ok(sender) and port in (465,587) and bool(user)==bool(password):
            return host,port,sender,user,password
    except (OSError,ValueError,TypeError):
        pass
    return None

def smtp_summary(root):
    cfg=options(root)
    if not cfg:
        return dict(configured=False)
    host,port,sender,user,_=cfg
    return dict(configured=True,host=host,port=port,sender=sender,authentication=bool(user),
                security='Implicit TLS' if port==465 else 'STARTTLS')

def smtp_problem(exc,stage):
    """Map to actionable safe text. Never display the server's raw reply,
    exception arguments, password, message body or recipient address."""
    code=getattr(exc,'smtp_code',None)
    suffix=f' (SMTP {code})' if type(code) is int and 100<=code<=599 else ''
    if isinstance(exc,smtplib.SMTPAuthenticationError):
        return 'Authentication rejected'+suffix+'. Verify the Gmail account and a valid Google App Password.'
    if isinstance(exc,ssl.SSLCertVerificationError):
        return 'TLS certificate verification failed. Check server time and trusted certificates; do not disable TLS verification.'
    if isinstance(exc,ssl.SSLError):
        return 'TLS handshake failed. Verify the SMTP host and security mode (587 STARTTLS or 465 implicit TLS).'
    if isinstance(exc,socket.gaierror):
        return 'DNS lookup failed. Check the SMTP host and Home Assistant DNS/internet connection.'
    if isinstance(exc,(TimeoutError,socket.timeout)):
        return 'Connection or SMTP response timed out. Check outbound internet access and the configured SMTP port.'
    if isinstance(exc,ConnectionRefusedError):
        return 'Connection refused. Check the SMTP host, port and outbound firewall.'
    if isinstance(exc,smtplib.SMTPRecipientsRefused):
        return 'The mail server refused the recipient. Verify the destination email address.'
    if isinstance(exc,smtplib.SMTPSenderRefused):
        return 'The mail server refused the sender'+suffix+'. Verify the configured From address.'
    if isinstance(exc,smtplib.SMTPNotSupportedError):
        return 'The mail server does not support the required SMTP operation. Check the port and TLS configuration.'
    if isinstance(exc,smtplib.SMTPResponseException):
        return 'The SMTP server rejected the operation'+suffix+'. Check the configured account, server and mail restrictions.'
    if isinstance(exc,smtplib.SMTPServerDisconnected):
        return 'The mail server closed the connection before a reply was received.'
    if isinstance(exc,OSError):
        return 'Network connection failed. Check Home Assistant internet access and SMTP port.'
    return 'Unexpected error during '+stage+'. Review the configuration and try the diagnostic tests.'

def smtp_execute(cfg,mode='send',message=None,transport=None):
    """Return explicit TLS/auth/submission checks, with uncertainty only when
    a message might have reached the SMTP server. A failed QUIT cannot undo
    a successful DATA acknowledgment."""
    checks=[];stage='connection';mail=None
    def passed(stage,detail):
        checks.append(dict(stage=stage,ok=True,detail=detail))
    try:
        host,port,sender,user,password=cfg
        if transport is not None:
            stage='submission'
            transport(cfg,message)
            passed(stage,'Message accepted by the mail server.')
        else:
            ctx=ssl.create_default_context()
            if port==465:
                stage='connection / TLS'
                mail=smtplib.SMTP_SSL(host,port,timeout=12,context=ctx)
                passed('connection','Connected to SMTP server.')
                passed('TLS','Encrypted connection established; certificate verified.')
            else:
                mail=smtplib.SMTP(host,port,timeout=12)
                passed('connection','Connected to SMTP server.')
                stage='TLS'
                mail.starttls(context=ctx)
                passed(stage,'STARTTLS established; certificate verified.')
            if mode!='connection':
                stage='authentication'
                if user:
                    mail.login(user,password)
                    passed(stage,'SMTP authentication accepted.')
                else:
                    passed(stage,'No SMTP authentication configured (relay mode).')
            if mode=='send':
                stage='submission'
                refused=mail.send_message(message)
                if refused:
                    raise smtplib.SMTPRecipientsRefused(refused)
                passed(stage,'Message accepted by the mail server. Check the inbox or spam folder.')
        return dict(ok=True,state='sent' if mode=='send' else 'passed',checks=checks,
                    detail=checks[-1]['detail'])
    except Exception as exc:
        # Explicit server refusal or any failure before message submission is
        # known not to have accepted the message. Only an interrupted or
        # otherwise indeterminate submission needs manual review.
        definite=isinstance(exc,(smtplib.SMTPResponseException,smtplib.SMTPRecipientsRefused))
        uncertain=stage=='submission' and not definite
        detail=smtp_problem(exc,stage)
        if uncertain:
            detail+=' Delivery was not confirmed; check the sender Sent folder and recipient inbox before retrying.'
        checks.append(dict(stage=stage,ok=False,detail=detail))
        return dict(ok=False,state='review' if uncertain else 'failed',checks=checks,detail=stage+': '+detail)
    finally:
        if mail is not None:
            # The message is already accepted or rejected. Ignore QUIT/close
            # errors so they do not erase a definite submission result.
            try:mail.quit()
            except Exception:pass
            finally:
                try:mail.close()
                except Exception:pass

def mail_diagnostic(db,root,d,op):
    cfg=options(root)
    if not cfg:
        return dict(ok=False,state='not_configured',checks=[dict(stage='configuration',ok=False,detail='Configure the SMTP host, port, sender and credentials in Home Assistant.')],detail='Email is not configured.')
    if op=='mail_test_connection':
        return smtp_execute(cfg,mode='connection')
    if op=='mail_test_auth':
        return smtp_execute(cfg,mode='auth')
    # Only allow the configured sender or an active household recipient.
    pid=clean(d,'person',36)
    recipient=cfg[2]
    if pid:
        with db() as c:recipient=person(c,pid)['email']
    m=EmailMessage();m['From']=cfg[2];m['To']=recipient
    m['Subject']='Gilbert Collective test email'
    m['Date']=formatdate(localtime=False)
    m['Message-ID']='<'+str(uuid.uuid4())+'@gilbert-collective.local>'
    m.set_content('This is a test notification from The Gilbert Collective. No household request was created.')
    return smtp_execute(cfg,message=m)

def person(c,ident,active=True):
    p=c.execute('SELECT * FROM gc_people WHERE id=?',(ident,)).fetchone()
    if not p or (active and not p['active']):raise ValueError('Choose an active family member.')
    return p

def context(c,item):
    row=c.execute('SELECT id,name,location,category FROM items WHERE id=?',(item,)).fetchone()
    if not row:raise ValueError('Inventory item not found.')
    cursor=row['id'] if row['category'] in ('Location','Storage tote') else row['location']
    route=[];owner='';seen=set()
    while cursor and cursor not in seen and len(seen)<100:
        seen.add(cursor)
        loc=c.execute('SELECT id,name,location FROM items WHERE id=?',(cursor,)).fetchone()
        if not loc:break
        route.append(loc['id']+' · '+(loc['name'] or ''))
        if not owner:
            p=c.execute('SELECT p.id FROM gc_location_owners o JOIN gc_people p ON p.id=o.person WHERE o.location=? AND p.active=1',(cursor,)).fetchone()
            if p:owner=p[0]
        cursor=loc['location']
    return row, ' / '.join(reversed(route)),owner

def dispatch(db,root,d,admin=False):
    op=d.get('op','list')
    if op in ('mail_test_connection','mail_test_auth','mail_test_send'):
        if not admin:raise ValueError('Manage this from the household administrator workspace.')
        return mail_diagnostic(db,root,d,op)
    with db() as c:
        if op=='list':
            people=[dict(r) for r in c.execute('SELECT id,name,active'+(',email' if admin else '')+' FROM gc_people ORDER BY name,id')]
            requests=[dict(r) for r in c.execute('SELECT id,item,item_name,location,requester,recipient,requester_name,recipient_name,scope,note,created,updated,status,email_state'+(',email_detail,email_attempted' if admin else '')+' FROM gc_requests ORDER BY created DESC,id DESC')]
            return dict(people=people,requests=requests,mail_ready=bool(options(root)),admin=admin,**({'mail_config':smtp_summary(root)} if admin else {}),owners=[dict(r) for r in c.execute('SELECT * FROM gc_location_owners')] if admin else [],locations=[dict(r) for r in c.execute("SELECT id,name FROM items WHERE category IN ('Location','Storage tote') ORDER BY name")] if admin else [])
        if op=='context':
            row,location,owner=context(c,clean(d,'item',80,True))
            return dict(item=row['id'],name=row['name'],location=location,owner=owner)
        if op in ('save_person','assign_owner','retry'):
            if not admin:raise ValueError('Manage this from the household administrator workspace.')
        if op=='save_person':
            ident=clean(d,'id',36)
            name=clean(d,'name',100,True);email=clean(d,'email',254,True)
            if not email_ok(email) or any(ord(x)<32 for x in name):raise ValueError('Enter a valid name and email address.')
            active=d.get('active',True)
            if type(active) is not bool:raise ValueError('Invalid active status.')
            if ident:person(c,ident,False)
            else:ident=str(uuid.uuid4())
            c.execute('INSERT INTO gc_people VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,email=excluded.email,active=excluded.active',(ident,name,email,int(active)))
            return dict(id=ident)
        if op=='assign_owner':
            loc=clean(d,'location',80,True);pid=clean(d,'person',36)
            if not c.execute("SELECT 1 FROM items WHERE id=? AND category IN ('Location','Storage tote')",(loc,)).fetchone():raise ValueError('Choose a storage location.')
            if pid:
                person(c,pid)
                c.execute('INSERT INTO gc_location_owners VALUES(?,?) ON CONFLICT(location) DO UPDATE SET person=excluded.person',(loc,pid))
            else:c.execute('DELETE FROM gc_location_owners WHERE location=?',(loc,))
            return dict(ok=True)
        if op=='create':
            rid=str(uuid.UUID(clean(d,'id',36,True)))
            item=clean(d,'item',80,True);sender=clean(d,'requester',36,True);receiver=clean(d,'recipient',36,True)
            scope=clean(d,'scope',200,True);note=clean(d,'note',2000)
            c.execute('BEGIN IMMEDIATE')
            old=c.execute('SELECT * FROM gc_requests WHERE id=?',(rid,)).fetchone()
            if old:
                if tuple(old[k] for k in ('item','requester','recipient','scope','note'))!=(item,sender,receiver,scope,note):raise ValueError('Request ID already used.')
                return dict(id=rid,email_state=old['email_state'])
            if sender==receiver:raise ValueError('Choose another family member.')
            a=person(c,sender);b=person(c,receiver);row,location,_=context(c,item)
            mail='queued' if options(root) else 'not_configured';t=stamp()
            c.execute('INSERT INTO gc_requests(id,item,item_name,location,requester,recipient,requester_name,recipient_name,recipient_email,scope,note,created,updated,status,email_state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,item,row['name'] or item,location,sender,receiver,a['name'],b['name'],b['email'],scope,note,t,t,'pending',mail))
            c.execute('INSERT INTO gc_request_events(request,status,created) VALUES(?,?,?)',(rid,'pending',t))
            return dict(id=rid,email_state=mail)
        if op in ('status','retry'):
            rid=clean(d,'id',36,True)
            c.execute('BEGIN IMMEDIATE')
            r=c.execute('SELECT * FROM gc_requests WHERE id=?',(rid,)).fetchone()
            if not r:raise ValueError('Request not found.')
            if op=='retry':
                if r['email_state'] not in ('failed','review','not_configured') or r['status'] in ('completed','cancelled'):raise ValueError('This email cannot be retried.')
                if not options(root):raise ValueError('Configure request email in the HA add-on first.')
                c.execute("UPDATE gc_requests SET email_state='queued',email_detail='',email_attempted='' WHERE id=?",(rid,))
                return dict(ok=True)
            new=clean(d,'status',30,True);actor=clean(d,'person',36,True);person(c,actor)
            allowed={'pending':{'acknowledged','ready','cancelled'},'acknowledged':{'ready','cancelled'},'ready':{'completed','cancelled'}}
            if new==r['status']:return dict(ok=True)
            if new not in allowed.get(r['status'],set()) or (new in ('acknowledged','ready') and actor!=r['recipient']) or actor not in (r['requester'],r['recipient']):raise ValueError('Request status changed or action is not available to this profile.')
            t=stamp();c.execute('UPDATE gc_requests SET status=?,updated=? WHERE id=?',(new,t,rid))
            if new=='cancelled':c.execute("UPDATE gc_requests SET email_state='cancelled' WHERE id=? AND email_state IN ('queued','not_configured','failed')",(rid,))
            c.execute('INSERT INTO gc_request_events(request,status,created) VALUES(?,?,?)',(rid,new,t))
            return dict(ok=True)
        raise ValueError('Unknown request action.')

def send_one(db,root,transport=None):
    cfg=options(root)
    if not cfg:return False
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        r=c.execute("SELECT * FROM gc_requests WHERE email_state='queued' ORDER BY created,id LIMIT 1").fetchone()
        if not r:return False
        c.execute("UPDATE gc_requests SET email_state='sending',email_detail='',email_attempted=? WHERE id=?",(stamp(),r['id']))
    try:
        host,port,sender,user,password=cfg
        m=EmailMessage();m['From']=sender;m['To']=r['recipient_email'];m['Subject']='Gilbert Collective request: '+r['item']
        m['Date']=formatdate(localtime=False);m['Message-ID']='<'+r['id']+'@gilbert-collective.local>'
        m.set_content(f"{r['requester_name']} would like to get {r['item']} — {r['item_name']}.\n\nRequested from: {r['recipient_name']}\nLocation: {r['location'] or 'Unassigned'}\nRequest: {r['scope']}\nNote: {r['note'] or 'None'}\n\nOpen Family Requests in the Gilbert Collective to respond.")
        result=smtp_execute(cfg,message=m,transport=transport)
    except Exception:
        # Message preparation failed, before any network submission.
        result=dict(state='failed',detail='Message preparation failed. Check the sender and recipient email addresses.')
    with db() as c:
        c.execute("UPDATE gc_requests SET email_state=?,email_detail=? WHERE id=? AND email_state='sending'",
                  (result['state'],result['detail'],r['id']))
    if result['state']!='sent':
        print('Family request email: '+result['state']+' — '+result['detail'],flush=True)
    return True

def worker(db,root):
    while True:
        try:worked=send_one(db,root)
        except Exception:worked=False
        time.sleep(1 if worked else 5)
