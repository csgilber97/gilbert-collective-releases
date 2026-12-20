"""Authenticated desktop workspace over the existing private Samba share.
Separate workspace key grants inventory management; scan-only key remains scoped.
"""
import base64, hashlib, json, os, re, secrets, time, uuid, threading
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

def lane_for(action):
    if action in ('inventory','item','inventory_details'):return 'records'
    if action in ('photo','photo_thumbs','inventory_images'):return 'pictures'
    if action in ('inventory_prefetch_details','inventory_prefetch_images'):return 'prefetch'
    return 'main'

def process(share,key,db,dispatch,lane=None):
    share=Path(share); inbox=share/'workspace_requests'; outbox=share/'workspace_responses'
    # Only the mutation lane expires messages. Other lanes serve independent reads.
    for p in (outbox.glob('*.json') if lane in (None,'main') else []):
        try:
            if not p.is_symlink() and time.time()-p.stat().st_mtime>900:p.unlink()
        except OSError:pass
    files=sorted(inbox.glob('*.json'))
    if not files:return
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS desktop_requests(id TEXT PRIMARY KEY,created REAL NOT NULL)')
        if lane in (None,'main'):c.execute('DELETE FROM desktop_requests WHERE created<?',(time.time()-86400,))
    for p in files:
        try:
            if p.is_symlink() or not p.is_file():continue
            rid=str(uuid.UUID(p.stem))
            if p.stat().st_size>LIMIT:continue
            with p.open('rb') as f:
                # Read only the short request header to route large catalog/media files.
                prefix=f.read(512);match=re.search(rb'"action"\s*:\s*"([a-z_]+)"',prefix)
                if lane is not None and match and lane_for(match[1].decode())!=lane:continue
                f.seek(0);envelope=json.loads(f.read(LIMIT+1))
            req=verified(key,envelope)
            if req.get('id')!=rid or not isinstance(req.get('args'),dict) or (lane is not None and lane_for(req.get('action'))!=lane):continue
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
                action=req['action'].replace('inventory_prefetch_','inventory_');result=dispatch(action,req['args'])
                reply=dict(id=rid,ok=True,data=result)
            except Exception as e:reply=dict(id=rid,ok=False,error=str(e)[:500])
            atomic(outbox/p.name,signed(key,reply));p.unlink()
        except (ValueError,KeyError,TypeError,OSError):continue

def loop(share,key,db,dispatch):
    def serve(lane):
        while True:
            try:process(share,key,db,dispatch,lane)
            except Exception as e:print('Workspace bridge:',type(e).__name__,flush=True)
            time.sleep(.15 if lane in ('records','pictures') else .75)
    for lane in ('records','pictures','prefetch'):
        threading.Thread(target=serve,args=(lane,),daemon=True).start()
    serve('main')
