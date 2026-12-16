"""Private, bounded thumbnail library. No original media or paths are stored."""
import base64, io, json, re, shutil, sqlite3, uuid
from contextlib import contextmanager
from PIL import Image

MAX_JPEG=256*1024
BATCH=96
GB=1000**3
@contextmanager
def library(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(path,timeout=15)
    try:
        c.execute("CREATE TABLE IF NOT EXISTS thumbnails(sid TEXT,key TEXT,jpeg BLOB NOT NULL,PRIMARY KEY(sid,key)) WITHOUT ROWID")
        c.execute("CREATE TABLE IF NOT EXISTS totals(sid TEXT PRIMARY KEY,n INTEGER NOT NULL,bytes INTEGER NOT NULL)")
        yield c
        c.commit()
    except Exception:
        c.rollback();raise
    finally:c.close()

def dispatch(db,path,action,d,limit=20*GB,reserve=30*GB):
    pc=d.get('pc');device=str(uuid.UUID(d['device']))
    with db() as c:
        peer=c.execute("SELECT device FROM peers WHERE pc=?",(pc,)).fetchone()
        if not peer or peer[0]!=device:raise ValueError('Register this workstation first.')
        if action=='thumbnail_stats':
            with library(path) as t:
                return dict(scans=[dict(sid=s,count=n,bytes=b) for s,n,b in t.execute('SELECT sid,n,bytes FROM totals')],bytes=path.stat().st_size,limit=limit,free=shutil.disk_usage(path.parent).free,reserve=reserve)
        sid=str(uuid.UUID(d['sid']))
        row=c.execute('SELECT report FROM drive_scans WHERE scan_id=?',(sid,)).fetchone()
        if not row:raise ValueError('Wait for HA scan acceptance.')
        report=json.loads(row[0])
    if action=='thumbnail_read':
        keys=d['keys']
        if not isinstance(keys,list) or not 1<=len(keys)<=12 or any(not isinstance(k,str) or not re.fullmatch('[0-9a-f]{64}',k) for k in keys):raise ValueError('Invalid thumbnail keys.')
        with library(path) as t:
            return {k:base64.b64encode(r[0]).decode('ascii') for k in keys if (r:=t.execute('SELECT jpeg FROM thumbnails WHERE sid=? AND key=?',(sid,k)).fetchone())}
    if action!='thumbnail_write' or report.get('scanned_on_pc')!=pc:raise ValueError('Only the scanning workstation may upload.')
    entries=d['entries']
    if not isinstance(entries,list) or not 1<=len(entries)<=BATCH:raise ValueError('Invalid thumbnail batch.')
    decoded={}
    for k,s in entries:
        if not isinstance(k,str) or not re.fullmatch('[0-9a-f]{64}',k) or not isinstance(s,str) or len(s)>MAX_JPEG*2:raise ValueError('Invalid thumbnail.')
        raw=base64.b64decode(s,validate=True)
        if not 0<len(raw)<=MAX_JPEG:raise ValueError('Invalid thumbnail size.')
        with Image.open(io.BytesIO(raw)) as im:
            if im.format!='JPEG' or max(im.size)>256:raise ValueError('Expected a small JPEG thumbnail.')
            im.verify()
        decoded[k]=raw
    with library(path) as t:
        t.execute('BEGIN IMMEDIATE')
        new={k:v for k,v in decoded.items() if not t.execute('SELECT 1 FROM thumbnails WHERE sid=? AND key=?',(sid,k)).fetchone()}
        old=t.execute('SELECT n,bytes FROM totals WHERE sid=?',(sid,)).fetchone() or (0,0)
        if old[0]+len(new)>int(report['counts']['photos']):raise ValueError('Thumbnail count exceeds accepted photo count.')
        size=sum(map(len,new.values()))
        # Conservative allowance for SQLite page overhead and transaction journal.
        growth=size*3+1024*1024
        if new and (path.stat().st_size+growth>limit or shutil.disk_usage(path.parent).free-growth<reserve):raise ValueError('Thumbnail storage limit or HA free-space reserve reached.')
        t.executemany('INSERT INTO thumbnails VALUES (?,?,?)',((sid,k,v) for k,v in new.items()))
        t.execute('INSERT OR REPLACE INTO totals VALUES (?,?,?)',(sid,old[0]+len(new),old[1]+size))
        return list(decoded)
