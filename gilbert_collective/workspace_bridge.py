"""Authenticated desktop workspace over the existing private Samba share.
Separate workspace key grants inventory management; scan-only key remains scoped.
"""
import base64, hashlib, json, os, re, secrets, time, uuid
from pathlib import Path
from sync_client import signed, verified, atomic, canonical
LIMIT=24*1024*1024
def setup(data,share):
    for n in ('workspace_requests','workspace_responses'):
        (Path(share)/n).mkdir(parents=True,exist_ok=True)
    p=Path(data)/'workspace-pairing-key'
    try:
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,'w') as f:f.write(secrets.token_hex(32))
    except FileExistsError:pass
    key=p.read_text().strip()
    if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('Invalid workspace key')
    return key

def process(share,key,db,dispatch):
    share=Path(share); inbox=share/'workspace_requests'; outbox=share/'workspace_responses'
    # Expire old messages, including responses containing photographs.
    for p in outbox.glob('*.json'):
        try:
            if not p.is_symlink() and time.time()-p.stat().st_mtime>900:p.unlink()
        except OSError:pass
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS desktop_requests(id TEXT PRIMARY KEY,created REAL NOT NULL)')
        c.execute('DELETE FROM desktop_requests WHERE created<?',(time.time()-86400,))
    for p in sorted(inbox.glob('*.json')):
        try:
            if p.is_symlink() or not p.is_file():continue
            rid=str(uuid.UUID(p.stem))
            if p.stat().st_size>LIMIT:continue
            with p.open('rb') as f: envelope=json.loads(f.read(LIMIT+1))
            req=verified(key,envelope)
            if req.get('id')!=rid or not isinstance(req.get('args'),dict):continue
            stamp=float(req['created'])
            if not 0<=time.time()-stamp<=300 and not -30<=time.time()-stamp<0:
                p.unlink();continue
            # Persist the request ID before dispatch: never repeat a mutation after a crash.
            with db() as c:
                cur=c.execute('INSERT OR IGNORE INTO desktop_requests VALUES (?,?)',(rid,time.time()))
                fresh=cur.rowcount
            if not fresh:
                if not (outbox/p.name).exists():
                    atomic(outbox/p.name,signed(key,dict(id=rid,ok=False,error='Request already processed or interrupted; check inventory before retrying.')))
                p.unlink();continue
            try:
                result=dispatch(req['action'],req['args'])
                reply=dict(id=rid,ok=True,data=result)
            except Exception as e:reply=dict(id=rid,ok=False,error=str(e)[:500])
            atomic(outbox/p.name,signed(key,reply));p.unlink()
        except (ValueError,KeyError,TypeError,OSError):continue

def loop(share,key,db,dispatch):
    while True:
        try:process(share,key,db,dispatch)
        except Exception as e:print('Workspace bridge:',type(e).__name__,flush=True)
        time.sleep(.75)
