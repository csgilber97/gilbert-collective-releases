import hashlib,hmac,json,os,uuid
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
