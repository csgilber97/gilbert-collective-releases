"""Inventory photo identity, label versions and local barcode decoding."""
import base64, hashlib, io, json, re
from PIL import Image

LABEL_VERSION=2

def clean(value):
    return ' '.join(str(value or '').split())

def short(value, limit):
    value=clean(value)
    return value if len(value)<=limit else value[:limit-1].rstrip()+'…'

def contents(item):
    try:
        objects=json.loads(item.get('objects') or '[]') if isinstance(item.get('objects'),str) else item.get('objects') or []
        names=' • '.join(clean(o.get('name')) for o in objects if clean(o.get('name')))
    except (ValueError, TypeError, AttributeError):
        names=''
    return names or clean(item.get('contents')) or clean(item.get('summary'))

def qr_payload(item):
    ident=item['id']
    if item['category']=='Hard drive':
        # Dense payloads on compact tape are harder to scan. Keep it short.
        description=short(' '.join(filter(None,[clean(item.get('brand')),clean(item.get('capacity')),clean(item.get('name'))])),56)
        return ident+'\n'+description if description else ident
    description=short(item.get('name'),48)
    body=short(contents(item),80) if item['category']=='Storage tote' else ''
    return '\n'.join(filter(None,[ident,description,body]))

def fingerprint(item):
    # Location and dynamic scan statistics deliberately do not require a reprint.
    return hashlib.sha256(json.dumps([LABEL_VERSION,qr_payload(item),
       *[clean(item.get(k)) for k in ('name','brand','model','capacity','contents','summary','objects','specs')]],
       ensure_ascii=False).encode()).hexdigest()

def init(c):
    c.executescript("""
    CREATE INDEX IF NOT EXISTS gc_photos_item ON photos(item,id);
    CREATE INDEX IF NOT EXISTS gc_moves_item ON moves(item,id);
    CREATE TABLE IF NOT EXISTS gc_photo_tokens(id INTEGER PRIMARY KEY, token TEXT NOT NULL);
    INSERT OR IGNORE INTO gc_photo_tokens SELECT id,lower(hex(randomblob(16))) FROM photos;
    CREATE TRIGGER IF NOT EXISTS gc_photo_new AFTER INSERT ON photos BEGIN
      INSERT OR REPLACE INTO gc_photo_tokens VALUES(new.id,lower(hex(randomblob(16))));
    END;
    CREATE TRIGGER IF NOT EXISTS gc_photo_change AFTER UPDATE ON photos BEGIN
      INSERT OR REPLACE INTO gc_photo_tokens VALUES(new.id,lower(hex(randomblob(16))));
    END;
    CREATE TRIGGER IF NOT EXISTS gc_photo_deleted AFTER DELETE ON photos BEGIN
      DELETE FROM gc_photo_tokens WHERE id=old.id;
    END;
    CREATE TABLE IF NOT EXISTS gc_label_sent(job INTEGER PRIMARY KEY,item TEXT NOT NULL,fingerprint TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS gc_label_sent_item ON gc_label_sent(item,job);
    """)

def photo_refs(c, ident):
    return [dict(x) for x in c.execute('SELECT p.id,t.token FROM photos p JOIN gc_photo_tokens t ON t.id=p.id WHERE p.item=? ORDER BY p.id',(ident,))]

def enrich(c, items):
    # Load label and photo identities in set queries; no original blobs.
    first={}
    for p in c.execute('SELECT p.item,p.id,t.token FROM photos p JOIN gc_photo_tokens t ON p.id=t.id ORDER BY p.id'):
        first.setdefault(p['item'],[]).append(dict(id=p['id'],token=p['token']))
    last={r['item']:dict(r) for r in c.execute("""SELECT l.item,l.fingerprint,j.created FROM gc_label_sent l JOIN jobs j ON j.id=l.job
        WHERE j.state='sent' AND l.job=(SELECT max(l2.job) FROM gc_label_sent l2 JOIN jobs j2 ON j2.id=l2.job WHERE l2.item=l.item AND j2.state='sent')""")}
    old={x[0] for x in c.execute("SELECT DISTINCT item FROM jobs WHERE state='sent'")}
    for i in items:
        refs=first.get(i['id'],[])
        i['photo_refs']=refs
        i['photo_token']=refs[0]['token'] if refs else ''
        previous=last.get(i['id'])
        i['label_status']='current' if previous and previous['fingerprint']==fingerprint(i) else 'outdated' if previous or i['id'] in old else 'untracked'
        i['label_last_sent']=previous['created'] if previous else ''
    return items

def decode(data):
    import zxingcpp
    raw=base64.b64decode(data['image'],validate=True)
    if len(raw)>6_000_000: raise ValueError('Image too large')
    with Image.open(io.BytesIO(raw)) as im:
        if im.width*im.height>8_000_000:raise ValueError('Use a smaller image')
        # Try all supported linear and matrix formats, rotated/inverted as needed.
        results=zxingcpp.read_barcodes(im.convert('RGB'))
    good=[b for b in results if b.valid and b.text.strip()]
    if not good:return {'code':'','format':''}
    # Do not arbitrarily choose between multiple visible item labels.
    if len({b.text for b in good})!=1:return {'code':'','format':'','multiple':True}
    return {'code':good[0].text.strip(),'format':str(good[0].format)}
