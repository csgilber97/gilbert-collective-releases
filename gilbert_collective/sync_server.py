"""Local signed scan-report inbox. Only HA ingress can reveal the pairing key."""
import hashlib,json,os,re,secrets,time,uuid
from pathlib import Path
from sync_client import canonical,signed,verified,atomic
def setup(data,share):
    share=Path(share)
    for sub in ('inbox','receipts'):(share/sub).mkdir(parents=True,exist_ok=True)
    p=Path(data)/'desktop-pairing-key'
    try:
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f:f.write(secrets.token_hex(32))
    except FileExistsError:pass
    key=p.read_text().strip()
    if not re.fullmatch('[0-9a-f]{64}',key):raise ValueError('Invalid server pairing key')
    return key
def process(share,key,importer):
    share=Path(share)
    for p in sorted((share/'inbox').glob('*.json')):
        try:
            if p.is_symlink() or not p.is_file() or p.stat().st_size>65536:continue
            sid=str(uuid.UUID(p.stem))
            with p.open('rb') as f: envelope=json.loads(f.read(65537))
            report=verified(key,envelope)
            if report.get('scan_id')!=sid:continue
            digest=hashlib.sha256(canonical(report)).hexdigest()
            try:
                importer(report);status='accepted';message='Saved to inventory'
            except (ValueError,KeyError,TypeError,AssertionError) as e:status='review';message=str(e)[:500]
            atomic(share/'receipts'/p.name,signed(key,dict(scan_id=sid,digest=digest,status=status,message=message)))
            p.unlink()
        except (OSError,ValueError,KeyError,TypeError):continue
def loop(share,key,importer):
    while True:
        try:process(share,key,importer)
        except Exception as e:print('Desktop synchronization:',type(e).__name__,flush=True)
        time.sleep(5)
