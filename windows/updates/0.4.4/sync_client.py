"""Authenticated local Samba outbox. No source file contents are sent."""
import hashlib,hmac,json,os,re,uuid
from pathlib import Path

def canonical(v): return json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode('ascii')
def signed(key,payload): return {'payload':payload,'mac':hmac.new(bytes.fromhex(key),canonical(payload),hashlib.sha256).hexdigest()}
def verified(key,obj):
    if not isinstance(obj,dict) or not isinstance(obj.get('payload'),dict): raise ValueError('Invalid sync message')
    if not hmac.compare_digest(str(obj.get('mac','')),signed(key,obj['payload'])['mac']): raise ValueError('Pairing key mismatch or invalid signature')
    return obj['payload']
def atomic(path,obj):
    temp=path.with_name('.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as f: json.dump(obj,f,ensure_ascii=True)
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()
def sync(folder,key,indexes,retry_reviews=False):
    if not re.fullmatch('[a-fA-F0-9]{64}',key):raise ValueError('Enter the 64-character pairing key from HA.')
    folder=Path(folder)
    if not folder.is_dir() or not (folder/'inbox').is_dir() or not (folder/'receipts').is_dir():raise ValueError('HA sync folder unavailable. Check Samba and HA add-on settings.')
    results=[]
    for path in sorted(Path(indexes).glob('*.json')):
        try:
            report=json.loads(path.read_text(encoding='utf-8'));sid=str(uuid.UUID(report['scan_id']))
            if not path.with_suffix('.sqlite3').is_file():raise ValueError('Local index missing')
            digest=hashlib.sha256(canonical(report)).hexdigest()
            receipt=folder/'receipts'/(sid+'.json'); request=folder/'inbox'/(sid+'.json')
            if receipt.exists():
                ack=verified(key,json.loads(receipt.read_text(encoding='utf-8')))
                if ack.get('scan_id')==sid and ack.get('digest')==digest:
                    # Re-submit the exact signed report; never convert a rejection into acceptance locally.
                    if not (retry_reviews and ack.get('status')=='review'):
                        results.append((report['asset_id'],sid,ack['status'],ack.get('message','')));continue
                    if not request.exists():atomic(request,signed(key,report))
                    results.append((report['asset_id'],sid,'queued','Rechecking previously rejected report'));continue
            if not request.exists():atomic(request,signed(key,report))
            results.append((report['asset_id'],sid,'queued','Waiting for HA receipt'))
        except (OSError,ValueError,KeyError,TypeError) as e:results.append((path.stem,'','error',str(e)))
    return results
