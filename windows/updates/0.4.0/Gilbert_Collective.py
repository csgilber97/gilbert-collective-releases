"""Gilbert Collective desktop workspace. Preserves v0.2.6 catalogs and pairing."""
import base64, datetime as dt, json, ntpath, os, re, shutil, sqlite3, threading, time, uuid
from pathlib import Path
from drive_engine import APP, discover, disk_for, scan, timestamp, listify
from sync_client import sync, signed, verified, atomic

DEFAULT_SHARE=r'\\homeassistant.local\share\gilbert_collective_sync'

def load(p,default):
    try:return json.loads(p.read_text(encoding='utf-8'))
    except (OSError,ValueError):return default

def save(p,data): atomic(p,data)

class Workspace:
    def __init__(self,root=APP):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True);self.indexes=self.root/'indexes';self.indexes.mkdir(exist_ok=True)
        self.cfg=load(self.root/'sync.json',{});self.pc=load(self.root/'workstation.json',{});self.hardware={'pc':{},'disks':[]};self.cancel=threading.Event();self.lock=threading.Lock();self.sync_lock=threading.Lock();self.job={'state':'idle','message':'Ready to index a stable drive.'};self.sync_state={'rows':[],'error':''};self.closed=False
        self.remote=self.root/'shared-indexes';self.remote.mkdir(exist_ok=True)
        if 'device' not in self.pc:
            self.pc['device']=str(uuid.uuid4());save(self.root/'workstation.json',self.pc)
        threading.Thread(target=self.background,daemon=True).start()
    def settings(self):return {'share':self.cfg.get('share',DEFAULT_SHARE),'paired':bool(self.cfg.get('workspace_key')),'scan_paired':bool(self.cfg.get('key')),'enabled':self.cfg.get('enabled',False),'pc_id':self.pc.get('pc_id','')}
    def configure(self,share,workspace_key,scan_key,pc_id,enabled):
        if not share.strip():raise ValueError('Enter the Samba share folder.')
        for key in (workspace_key,scan_key):
            if key and not re.fullmatch('[a-fA-F0-9]{64}',key.strip()):raise ValueError('Pairing keys must be 64 hexadecimal characters.')
        if pc_id and not re.fullmatch(r'PC-\d{3,}',pc_id):raise ValueError('Choose an existing PC asset ID.')
        self.cfg.update(share=share.strip(),enabled=bool(enabled));
        if workspace_key:self.cfg['workspace_key']=workspace_key.strip().lower()
        if scan_key:self.cfg['key']=scan_key.strip().lower()
        save(self.root/'sync.json',self.cfg)
        self.pc.update(pc_id=pc_id,hostname=self.hardware.get('pc',{}).get('hostname',self.pc.get('hostname','')),specs=self.hardware.get('pc',{}));save(self.root/'workstation.json',self.pc)
        return self.settings()
    def refresh_hardware(self):
        d=discover();self.hardware=d;return d
    def catalogs(self):
        out=[]
        for p in [*self.indexes.glob('*.json'),*self.remote.glob('*.json')]:
            r=load(p,{})
            if r.get('scan_id') and p.with_suffix('.sqlite3').is_file():out.append(r)
        return sorted(out,key=lambda x:x.get('created',''),reverse=True)
    def find(self,sid):
        sid=str(uuid.UUID(sid))
        for p in [*self.indexes.glob('*.json'),*self.remote.glob('*.json')]:
            r=load(p,{})
            if r.get('scan_id')==sid and p.with_suffix('.sqlite3').is_file():return p,r
        raise ValueError('Saved catalog not found.')
    def files(self,sid,category='all',query='',folder='',offset=0):
        p,r=self.find(sid);offset=max(0,int(offset));needle='%'+query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%';params=[needle]
        with sqlite3.connect(p.with_suffix('.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
            if category=='errors':
                data=db.execute("SELECT path,message,NULL,NULL FROM errors WHERE path LIKE ? ESCAPE '\\' ORDER BY path LIMIT 200 OFFSET ?",(needle,offset)).fetchall()
            else:
                where="path LIKE ? ESCAPE '\\'"
                if category=='folders':where+=" AND kind='folder'"
                elif category in ('photos','videos','documents','other'):where+=' AND category=?';params.append(category)
                elif category!='all':raise ValueError('Invalid category')
                if folder:
                    prefix=folder.rstrip('\\/')+'\\';where+=" AND substr(path,1,?)=? AND instr(substr(path,?), '\\')=0";params.extend([len(prefix),prefix,len(prefix)+1])
                data=db.execute('SELECT path,coalesce(category,kind),size,modified FROM entries WHERE '+where+" ORDER BY CASE WHEN kind='folder' THEN 0 ELSE 1 END,path LIMIT 200 OFFSET ?",(*params,offset)).fetchall()
        return [{'path':a,'name':ntpath.basename(a.rstrip('\\/')) or a,'type':b,'size':c,'modified':dt.datetime.fromtimestamp(d).isoformat(timespec='minutes') if d else ''} for a,b,c,d in data]
    def start_scan(self,disk,letter,asset):
        if not re.fullmatch('[A-Z]',letter) or not re.fullmatch(r'HD-\d{3,}',asset):raise ValueError('Select a mounted volume and existing HD asset.')
        if not re.fullmatch(r'PC-\d{3,}',self.pc.get('pc_id','')):raise ValueError('Set this computer’s PC asset ID in Settings first.')
        d=next((x for x in listify(self.hardware.get('disks')) if x['number']==disk),None)
        if not d or not any(v.get('letter')==letter for v in listify(d.get('parts'))):raise ValueError('Refresh hardware first.')
        if d.get('offline') or d.get('health','').lower() not in ('healthy','good','unknown',''):raise ValueError('Unhealthy drive: image safely before indexing.')
        with self.lock:
            if self.job['state']=='running':raise ValueError('A scan is already running.')
            self.job={'state':'running','message':'Checking source and destination…','started':time.time(),'counts':{},'asset_id':asset,'volume_letter':letter,'model':d['model'],'pc_id':self.pc['pc_id']};self.cancel.clear()
        pc_id=self.pc['pc_id']
        def work():
            try:
                current=disk_for(letter);dest=disk_for(self.root.drive[0].upper())
                if current['Number']!=disk or str(current.get('SerialNumber') or '').strip()!=d['serial'].strip() or current.get('Size')!=d['size']:raise ValueError('Drive changed; refresh and verify.')
                if current['Number']==dest['Number']:raise ValueError('Catalog must be on a different physical disk.')
                usage=shutil.disk_usage(letter+':\\');sid=str(uuid.uuid4());p=self.indexes/(asset+'-'+sid+'.sqlite3')
                def progress(c):self.job.update(counts=c,message='Indexing '+letter+':')
                counts,sizes=scan(letter+':\\',p,self.cancel,progress)
                if self.cancel.is_set():self.job.update(state='cancelled',ended=time.time(),message='Cancelled. Incomplete index retained; not synchronized.');return
                report=dict(schema=1,asset_id=asset,scan_id=sid,created=timestamp(),model=d['model'],serial=d['serial'].strip(),capacity_bytes=int(d['size']),bus=d['bus'],health=d['health'],operational_status=d['operational'],status='partial' if counts['errors'] or counts['skipped_links'] else 'indexed',counts=counts,volume_total_bytes=usage.total,volume_free_bytes=usage.free,scanned_on_pc=pc_id,volume_letter=letter,category_bytes=sizes)
                save(p.with_suffix('.json'),report);self.job.update(state='complete',ended=time.time(),counts=counts,message='Completed · saved locally · '+report['status'],scan_id=sid,report_status=report['status'])
                try:
                    import winsound
                    winsound.MessageBeep()
                except (ImportError,OSError):pass
                self.sync_now()
            except Exception as e:self.job.update(state='error',ended=time.time(),message=str(e))
        threading.Thread(target=work,daemon=True).start();return self.job
    def stop_scan(self):self.cancel.set();return True
    def progress(self):return dict(self.job)
    def _exchange(self):
        import socket,hashlib
        from sync_client import canonical
        pc=self.pc.get('pc_id')
        if not pc:raise ValueError('Choose this PC in Settings')
        ident=dict(pc=pc,device=self.pc['device'])
        reply=self.rpc('heartbeat',dict(ident,host=socket.gethostname(),state=self.job['state'],asset=self.job.get('asset_id','')))
        self.sync_state.update(peers=reply['peers'],confirmed=reply['seen'])
        published={x['sid']:x['pages'] for x in reply['catalogs']}
        self.sync_state['published']=list(published)
        local={x['scan_id'] for x in self.catalogs()}
        # Limit work per cycle to keep the heartbeat and inventory responsive.
        deadline=time.monotonic()+15
        for sid,pages in published.items():
            if sid in local:continue
            sid=str(uuid.UUID(sid))
            dest=self.remote/(sid+'.sqlite3')
            with sqlite3.connect(dest) as db:
                db.execute('CREATE TABLE IF NOT EXISTS entries(path TEXT PRIMARY KEY,kind TEXT,size INTEGER,modified REAL,category TEXT)')
                db.execute('CREATE TABLE IF NOT EXISTS errors(path TEXT,message TEXT)')
                db.execute('CREATE TABLE IF NOT EXISTS progress(n integer,report text)')
                row=db.execute('select * from progress').fetchone()
                n=row[0] if row else 0
                report=json.loads(row[1]) if row else None
                while n<pages:
                    part=self.rpc('catalog_read',dict(ident,sid=sid,n=n))
                    if part['pages']!=pages or part['report']['scan_id']!=sid or hashlib.sha256(canonical(part['data'])).hexdigest()!=part['digest']:raise ValueError('Invalid catalog page')
                    report=part['report']
                    entries,errors=part['data']
                    db.executemany('insert into entries values(?,?,?,?,?)',entries)
                    db.executemany('insert into errors values(?,?)',errors)
                    n+=1
                    db.execute('delete from progress')
                    db.execute('insert into progress values(?,?)',(n,json.dumps(report)))
                    db.commit()
                    if time.monotonic()>deadline:return
                counts=report['counts']
                if db.execute('select count(*) from entries').fetchone()[0]!=counts['files']+counts['folders'] or db.execute('select count(*) from errors').fetchone()[0]!=counts['errors']:raise ValueError('Incomplete catalog')
            save(dest.with_suffix('.json'),report)
        for asset,sid,status,_ in self.sync_state['rows']:
            if status!='accepted' or sid in published:continue
            p,report=self.find(sid)
            if report.get('scanned_on_pc',pc)!=pc:continue
            n=self.rpc('catalog_start',dict(ident,sid=sid,report=report))
            with sqlite3.connect(p.with_suffix('.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
                rows=db.execute('select path,kind,size,modified,category from entries order by rowid')
                errs=db.execute('select path,message from errors order by rowid')
                i=0
                while True:
                    data=[rows.fetchmany(4000),errs.fetchmany(1000)]
                    if i and not any(data):break
                    if i>=n:
                        digest=hashlib.sha256(canonical(data)).hexdigest()
                        if self.rpc('catalog_write',dict(ident,sid=sid,n=i,data=data,digest=digest))!=i+1:raise ValueError('Page not confirmed')
                    i+=1
                    if time.monotonic()>deadline and i>n:return
    def sync_now(self):
        if not self.cfg.get('enabled'):self.sync_state={'rows':[],'error':''};return self.sync_state
        if not self.sync_lock.acquire(False):return self.sync_state
        try:
            results=sync(self.cfg.get('share',DEFAULT_SHARE),self.cfg['key'],self.indexes) if self.cfg.get('key') else []
            self.sync_state=dict(self.sync_state,rows=results,error='')
            if self.cfg.get('workspace_key'):self._exchange()
            elif not self.cfg.get('key'):raise ValueError('Pair workstation in Settings')

        except Exception as e:self.sync_state={'rows':self.sync_state.get('rows',[]),'error':str(e)}
        finally:self.sync_lock.release()
        return self.sync_state
    def background(self):
        while not self.closed:self.sync_now();time.sleep(10)
    def sync_status(self):return self.sync_state
    def rpc(self,action,args=None):
        key=self.cfg.get('workspace_key','');share=Path(self.cfg.get('share',DEFAULT_SHARE));inbox=share/'workspace_requests';outbox=share/'workspace_responses'
        if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('Pair the integrated workspace in Settings (requires HA workspace update).')
        if not inbox.is_dir() or not outbox.is_dir():raise ValueError('HA workspace bridge unavailable. Install the matching HA update and check Samba.')
        rid=str(uuid.uuid4());req={'id':rid,'created':time.time(),'action':action,'args':args or {}};target=inbox/(rid+'.json');response=outbox/target.name
        atomic(target,signed(key,req));end=time.monotonic()+60
        while time.monotonic()<end:
            if response.exists():
                ack=verified(key,json.loads(response.read_text(encoding='utf-8')))
                if ack.get('id')!=rid:raise ValueError('Unexpected workspace response.')
                response.unlink()
                if not ack.get('ok'):raise ValueError(ack.get('error','Request rejected'))
                return ack.get('data')
            time.sleep(.25)
        raise TimeoutError('No HA confirmation. For a save or print, check inventory or queue before retrying.')
    def inventory(self):
        cache=self.root/'inventory-cache.json'
        try:
            data=self.rpc('inventory');save(cache,data);return data
        except (OSError,ValueError) as e:
            data=load(cache,None)
            if not data:raise
            return dict(data,offline=True,reason=str(e))
    def item(self,ident):return self.rpc('item',{'id':ident})
    def photo(self,ident):return self.rpc('photo',{'id':ident})
    def label(self,ident):return self.rpc('label',{'id':ident})
    def print_label(self,ident):return self.rpc('print',{'id':ident})
    def save_item(self,data):return self.rpc('edit' if data.get('id') else 'register',data)
    def analyze(self,data):return self.rpc('analyze',data)
    def resolve(self,sid):
        _,report=self.find(sid);return self.rpc('approve_scan',{'report':report})

if __name__=='__main__':
    try:import webview
    except ImportError:raise SystemExit('Install the desktop interface first: python -m pip install pywebview')
    api=Workspace();window=webview.create_window('The Gilbert Collective',html=Path(__file__).with_name('workspace.html').read_text(encoding='utf-8'),js_api=api,width=1360,height=850,min_size=(980,650))
    def closing():
        return api.job.get('state')!='running'
    window.events.closing += closing
    webview.start(gui='edgechromium' if os.name=='nt' else None); api.closed=True;api.cancel.set()
