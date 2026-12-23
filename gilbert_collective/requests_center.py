"""Household requests; shared SQLite and a durable, explicit SMTP outbox."""
import datetime, json, re, smtplib, ssl, time, uuid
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
        UPDATE gc_requests SET email_state='review' WHERE email_state='sending';
        """)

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
    with db() as c:
        if op=='list':
            people=[dict(r) for r in c.execute('SELECT id,name,active'+(',email' if admin else '')+' FROM gc_people ORDER BY name,id')]
            requests=[dict(r) for r in c.execute('SELECT id,item,item_name,location,requester,recipient,requester_name,recipient_name,scope,note,created,updated,status,email_state FROM gc_requests ORDER BY created DESC,id DESC')]
            return dict(people=people,requests=requests,mail_ready=bool(options(root)),admin=admin,owners=[dict(r) for r in c.execute('SELECT * FROM gc_location_owners')] if admin else [],locations=[dict(r) for r in c.execute("SELECT id,name FROM items WHERE category IN ('Location','Storage tote') ORDER BY name")] if admin else [])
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
            c.execute('INSERT INTO gc_requests VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,item,row['name'] or item,location,sender,receiver,a['name'],b['name'],b['email'],scope,note,t,t,'pending',mail))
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
                c.execute("UPDATE gc_requests SET email_state='queued' WHERE id=?",(rid,))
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
        c.execute("UPDATE gc_requests SET email_state='sending' WHERE id=?",(r['id'],))
    result='review'
    try:
        host,port,sender,user,password=cfg
        m=EmailMessage();m['From']=sender;m['To']=r['recipient_email'];m['Subject']='Gilbert Collective request: '+r['item']
        m['Date']=formatdate(localtime=False);m['Message-ID']='<'+r['id']+'@gilbert-collective.local>'
        m.set_content(f"{r['requester_name']} would like to get {r['item']} — {r['item_name']}.\n\nRequested from: {r['recipient_name']}\nLocation: {r['location'] or 'Unassigned'}\nRequest: {r['scope']}\nNote: {r['note'] or 'None'}\n\nOpen Family Requests in the Gilbert Collective to respond.")
        if transport:transport(cfg,m)
        else:
            ctx=ssl.create_default_context()
            with (smtplib.SMTP_SSL(host,port,timeout=15,context=ctx) if port==465 else smtplib.SMTP(host,port,timeout=15)) as mail:
                if port!=465:mail.starttls(context=ctx)
                if user:mail.login(user,password)
                mail.send_message(m)
        result='sent'
    except (smtplib.SMTPAuthenticationError,smtplib.SMTPRecipientsRefused,smtplib.SMTPSenderRefused,smtplib.SMTPConnectError,ConnectionRefusedError,ssl.SSLCertVerificationError):
        result='failed'
    except Exception:
        # An interrupted SMTP session may already have delivered: never auto-resend.
        result='review'
    with db() as c:c.execute('UPDATE gc_requests SET email_state=? WHERE id=? AND email_state=\'sending\'',(result,r['id']))
    return True

def worker(db,root):
    while True:
        try:worked=send_one(db,root)
        except Exception:worked=False
        time.sleep(1 if worked else 5)
