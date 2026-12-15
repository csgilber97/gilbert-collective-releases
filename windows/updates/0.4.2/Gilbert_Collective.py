"""Gilbert Collective desktop workspace. Preserves v0.2.6 catalogs and pairing."""
import base64, datetime as dt, json, ntpath, os, re, shutil, sqlite3, threading, time, uuid
import hashlib, stat, subprocess
from pathlib import Path
from drive_engine import APP, discover, disk_for, scan, timestamp, listify, ps
from sync_client import sync, signed, verified, atomic

DEFAULT_SHARE=r'\\homeassistant.local\share\gilbert_collective_sync'

def load(p,default):
    try:return json.loads(p.read_text(encoding='utf-8'))
    except (OSError,ValueError):return default

def save(p,data): atomic(p,data)


# Preview cache is independent of the inventory and scan databases.
PREVIEW_EXTS={'.jpg','.jpeg','.png','.bmp','.gif','.tif','.tiff'}
PREVIEW_BUDGET=256*1024*1024
PREVIEW_LIMIT=256*1024
PREVIEW_PS=r'''
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Drawing
$jobs=@([Console]::In.ReadToEnd() | ConvertFrom-Json)
$out=@(foreach($j in $jobs){
 $stream=$null; $im=$null; $bmp=$null; $g=$null; $mem=$null
 try {
  $stream=[IO.File]::Open([string]$j.path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
  if($stream.Length -gt 67108864){throw 'File exceeds preview size limit'}
  $im=[Drawing.Image]::FromStream($stream,$true,$true)
  if([long]$im.Width*[long]$im.Height -gt 50000000){throw 'Image exceeds preview pixel limit'}
  try {
   $o=[BitConverter]::ToUInt16($im.GetPropertyItem(274).Value,0)
   $rot=@{2='RotateNoneFlipX';3='Rotate180FlipNone';4='Rotate180FlipX';5='Rotate90FlipX';6='Rotate90FlipNone';7='Rotate270FlipX';8='Rotate270FlipNone'}
   if($rot.ContainsKey([int]$o)){$im.RotateFlip([Drawing.RotateFlipType]$rot[[int]$o])}
  } catch {}
  $scale=[Math]::Min(1.0,([double]$j.edge/[Math]::Max($im.Width,$im.Height)))
  $w=[Math]::Max(1,[int][Math]::Round($im.Width*$scale));$h=[Math]::Max(1,[int][Math]::Round($im.Height*$scale))
  $bmp=New-Object Drawing.Bitmap($w,$h);$g=[Drawing.Graphics]::FromImage($bmp)
  $g.Clear([Drawing.Color]::White);$g.InterpolationMode=[Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
  $g.DrawImage($im,0,0,$w,$h);$mem=New-Object IO.MemoryStream
  $bmp.Save($mem,[Drawing.Imaging.ImageFormat]::Jpeg)
  [pscustomobject]@{key=$j.key;jpeg=[Convert]::ToBase64String($mem.ToArray());error=''}
 } catch { [pscustomobject]@{key=$j.key;jpeg='';error='Image unreadable or unsupported'} }
 finally {foreach($obj in @($g,$bmp,$im,$stream,$mem)){if($null -ne $obj){$obj.Dispose()}}}
})
ConvertTo-Json -InputObject @($out) -Compress -Depth 3
'''
def render_previews(jobs):
    if os.name!='nt':raise RuntimeError('Photo decoding requires Windows.')
    encoded=base64.b64encode(PREVIEW_PS.encode('utf-16-le')).decode('ascii')
    r=subprocess.run(['powershell.exe','-NoLogo','-NoProfile','-NonInteractive','-EncodedCommand',encoded],
        input=json.dumps(jobs,ensure_ascii=True),capture_output=True,text=True,encoding='ascii',errors='replace',
        timeout=45,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if r.returncode:raise RuntimeError('Windows photo decoder failed.')
    return listify(json.loads(r.stdout))

def preview_key(sid,path):
    return hashlib.sha256((sid+'\0'+path).encode('utf-8','surrogatepass')).hexdigest()

def valid_preview_source(report,letter):
    serial=str(report.get('serial') or '').strip()
    if not re.sub(r'[^A-Z0-9]','',serial.upper()) or re.fullmatch(r'(?:0+|UNKNOWN|NA|NONE|NOTAVAILABLE|DEFAULT(?:STRING)?|1234567890|C000BBBBAAAA)',re.sub(r'[^A-Z0-9]','',serial.upper())):
        raise ValueError('Drive serial is unavailable. Cannot safely match the original drive.')
    if not re.fullmatch('[A-Z]',letter):raise ValueError('Original volume is unavailable.')
    d=ps("Get-Partition -DriveLetter '"+letter+"' | Get-Disk | Select-Object Number,SerialNumber,FriendlyName,Size,@{Name='HealthStatus';Expression={[string]$_.HealthStatus}} | ConvertTo-Json -Compress")
    if not isinstance(d,dict) or str(d.get('SerialNumber') or '').strip().casefold()!=serial.casefold() or str(d.get('FriendlyName') or '').strip().casefold()!=str(report.get('model') or '').strip().casefold() or d.get('Size')!=report.get('capacity_bytes'):
        raise ValueError('Reconnect the original verified drive at its scanned letter.')
    if str(d.get('HealthStatus') or '').strip().lower() not in ('healthy','good'):
        # Get-Disk serializes HealthStatus as enum on some systems: use explicit string in query.
        raise ValueError('Current hardware health is not confirmed healthy.')

def safe_preview_path(path,letter,size,mtime):
    if not isinstance(path,str) or not re.fullmatch(r'[A-Za-z]:\\[^\\].*',path) or path[0].upper()!=letter or ntpath.normpath(path)!=path:
        raise ValueError('Not an original absolute volume path.')
    parts=path[3:].split('\\')
    if any(not p or p in ('.','..') or ':' in p or '/' in p or p.endswith(('.', ' ')) for p in parts):
        raise ValueError('Unsafe path.')
    if ntpath.splitext(path)[1].lower() not in PREVIEW_EXTS:raise ValueError('Preview format not supported.')
    if not isinstance(size,int) or not 0<size<=64*1024*1024:raise ValueError('File exceeds preview size limit.')
    here=Path(letter+':\\')
    for p in parts:
        here=here/p;info=here.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024):
            raise ValueError('Links and reparse points are not previewed.')
    if not stat.S_ISREG(info.st_mode) or info.st_size!=size or mtime is None or abs(info.st_mtime-mtime)>1:
        raise ValueError('File has changed since this scan.')
    return str(here)

class Workspace:
    def __init__(self,root=APP):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True);self.indexes=self.root/'indexes';self.indexes.mkdir(exist_ok=True)
        self.cfg=load(self.root/'sync.json',{});self.pc=load(self.root/'workstation.json',{});self.hardware={'pc':{},'disks':[]};self.cancel=threading.Event();self.lock=threading.Lock();self.sync_lock=threading.Lock();self.job={'state':'idle','message':'Ready to index a stable drive.'};self.sync_state={'rows':[],'error':''};self.closed=False
        self.remote=self.root/'shared-indexes';self.remote.mkdir(exist_ok=True)
        self.preview_lock=threading.Lock()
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
    def _preview_db(self):
        db=sqlite3.connect(self.root/'photo-previews.sqlite3',timeout=5)
        db.execute('CREATE TABLE IF NOT EXISTS thumbnails(key TEXT PRIMARY KEY, jpeg BLOB NOT NULL, touched REAL NOT NULL)')
        return db
    def preview_batch(self,sid,paths,large=False):
        # Only exact photo entries in an existing index can be previewed.
        if not isinstance(paths,list) or not 1<=len(paths)<=12 or any(not isinstance(x,str) or len(x)>32767 for x in paths):
            raise ValueError('Choose up to 12 indexed photos.')
        if large and len(paths)!=1:raise ValueError('Choose one photo for enlarged preview.')
        if not self.preview_lock.acquire(False):
            return [{'path':p,'state':'busy','message':'Photo decoder busy; retry.'} for p in paths]
        try:
            p,report=self.find(sid);sid=str(uuid.UUID(sid))
            with sqlite3.connect(p.with_suffix('.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as ix:
                entries={x:ix.execute("SELECT size,modified FROM entries WHERE path=? AND kind='file' AND category='photos'",(x,)).fetchone() for x in paths}
            db=self._preview_db()
            try:
                result={};missing=[]
                for x in paths:
                    key=preview_key(sid,x)
                    if not entries[x]:
                        result[x]={'path':x,'state':'unavailable','message':'Not an indexed photo.'};continue
                    row=db.execute('SELECT jpeg FROM thumbnails WHERE key=?',(key,)).fetchone()
                    if row and not large:
                        db.execute('UPDATE thumbnails SET touched=? WHERE key=?',(time.time(),key))
                        result[x]={'path':x,'state':'cached','jpeg':base64.b64encode(row[0]).decode('ascii')};continue
                    missing.append((x,key,row))
                reason=''
                if missing:
                    letter=str(report.get('volume_letter') or '').upper()
                    try:
                        if p.parent.resolve()!=self.indexes.resolve() or report.get('scanned_on_pc')!=self.pc.get('pc_id') or not self.pc.get('pc_id'):
                            raise ValueError('Original files are not on this workstation.')
                        if self.job.get('state')=='running':raise ValueError('Finish the drive scan before generating previews.')
                        valid_preview_source(report,letter)
                    except Exception as e:reason=str(e)[:180]
                    jobs=[];pending={}
                    for x,key,row in missing:
                        try:
                            if reason:raise ValueError(reason)
                            safe=safe_preview_path(x,letter,*entries[x])
                            jobs.append({'path':safe,'key':key,'edge':1600 if large else 256});pending[key]=(x,row)
                        except (OSError,ValueError) as e:
                            result[x]={'path':x,'state':'offline' if reason else 'unavailable','message':str(e)[:180]}
                            if row:result[x].update(state='cached',jpeg=base64.b64encode(row[0]).decode('ascii'),message='Offline thumbnail only')
                    decoded={}
                    if jobs:
                        try:decoded={a['key']:a for a in render_previews(jobs)}
                        except Exception:pass
                    for key,(x,row) in pending.items():
                        a=decoded.get(key,{})
                        try:
                            jpeg=base64.b64decode(a.get('jpeg',''),validate=True)
                            if not jpeg.startswith(b'\xff\xd8') or len(jpeg)>(2*1024*1024 if large else PREVIEW_LIMIT):raise ValueError('Preview unavailable')
                            if not large:db.execute('INSERT OR REPLACE INTO thumbnails VALUES (?,?,?)',(key,jpeg,time.time()))
                            result[x]={'path':x,'state':'preview','jpeg':base64.b64encode(jpeg).decode('ascii')}
                        except (ValueError,TypeError):
                            result[x]={'path':x,'state':'unavailable','message':'Image unreadable, unsupported or decoder timed out.'}
                            if row:result[x].update(state='cached',jpeg=base64.b64encode(row[0]).decode('ascii'),message='Cached thumbnail only')
                total=db.execute('SELECT coalesce(sum(length(jpeg)),0) FROM thumbnails').fetchone()[0]
                if total>PREVIEW_BUDGET:
                    for key,n in db.execute('SELECT key,length(jpeg) FROM thumbnails ORDER BY touched').fetchall():
                        db.execute('DELETE FROM thumbnails WHERE key=?',(key,));total-=n
                        if total<=PREVIEW_BUDGET:break
                db.commit()
                return [result[x] for x in paths]
            finally:db.close()
        finally:self.preview_lock.release()
    def preview_cache_info(self):
        with self.preview_lock:
            db=self._preview_db()
            try:
                n,size=db.execute('SELECT count(*),coalesce(sum(length(jpeg)),0) FROM thumbnails').fetchone()
                return {'count':n,'bytes':size,'limit':PREVIEW_BUDGET}
            finally:db.close()
    def clear_preview_cache(self):
        if not self.preview_lock.acquire(False):raise ValueError('Photo decoder busy; retry.')
        try:
            db=self._preview_db()
            try:
                db.execute('DELETE FROM thumbnails');db.commit();db.execute('VACUUM')
            finally:db.close()
            return True
        finally:self.preview_lock.release()
    def start_scan(self,disk,letter,asset):
        if not re.fullmatch('[A-Z]',letter) or not re.fullmatch(r'(?:HD|PC)-\d{3,}',asset):raise ValueError('Select a mounted volume and registered asset.')
        if not re.fullmatch(r'PC-\d{3,}',self.pc.get('pc_id','')):raise ValueError('Set this computer’s PC asset ID in Settings first.')
        d=next((x for x in listify(self.hardware.get('disks')) if x['number']==disk),None)
        if not d or not any(v.get('letter')==letter for v in listify(d.get('parts'))):raise ValueError('Refresh hardware first.')
        pc_index=asset.startswith('PC-')
        if pc_index and (asset!=self.pc.get('pc_id') or not (d.get('boot') or d.get('system') or str(d.get('bus','')).lower() in ('sata','ata','nvme','sas','raid','scsi')) or str(d.get('bus','')).lower() in ('usb','1394','sd','mmc')):raise ValueError('Only this computer’s internal disk may use its PC ID.')
        if d.get('offline') or d.get('health','').lower() not in ('healthy','good','unknown',''):raise ValueError('Unhealthy drive: image safely before indexing.')
        with self.lock:
            if self.job['state']=='running':raise ValueError('A scan is already running.')
            self.job={'state':'running','message':'Checking source and destination…','started':time.time(),'counts':{},'asset_id':asset,'volume_letter':letter,'model':d['model'],'pc_id':self.pc['pc_id']};self.cancel.clear()
        pc_id=self.pc['pc_id']
        def work():
            try:
                current=disk_for(letter);dest=disk_for(self.root.drive[0].upper())
                if current['Number']!=disk or str(current.get('SerialNumber') or '').strip()!=d['serial'].strip() or current.get('Size')!=d['size']:raise ValueError('Drive changed; refresh and verify.')
                if current['Number']==dest['Number'] and not pc_index:raise ValueError('Removable-drive catalogs must be on a different physical disk.')
                if pc_index and shutil.disk_usage(self.root).free<1024**3:raise ValueError('Keep at least 1 GB free for a local computer catalog.')
                usage=shutil.disk_usage(letter+':\\');sid=str(uuid.uuid4());p=self.indexes/(asset+'-'+sid+'.sqlite3')
                def progress(c):
                    if pc_index and shutil.disk_usage(self.root).free<512*1024**2:raise ValueError('Stopped to preserve at least 512 MB of free catalog storage.')
                    self.job.update(counts=c,message='Indexing '+letter+':')
                counts,sizes=scan(letter+':\\',p,self.cancel,progress,pc_index=pc_index,exclude_paths=(self.root.parent,))
                if self.cancel.is_set():self.job.update(state='cancelled',ended=time.time(),message='Cancelled. Incomplete index retained; not synchronized.');return
                report=dict(schema=1,asset_id=asset,scan_id=sid,created=timestamp(),model=d['model'],serial=d['serial'].strip(),capacity_bytes=int(d['size']),bus=d['bus'],health=d['health'],operational_status=d['operational'],status='partial' if counts['errors'] or counts['skipped_links'] else 'indexed',counts=counts,volume_total_bytes=usage.total,volume_free_bytes=usage.free,scanned_on_pc=pc_id,volume_letter=letter,category_bytes=sizes)
                if pc_index:report['scan_scope']='computer_files'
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
        self.sync_state.update(peers=reply['peers'],confirmed=reply['seen'],received_at=time.time())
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
        # A failed scan outbox must not prevent workstation check-ins.
        if not self.cfg.get('enabled'):
            self.sync_state=dict(self.sync_state,error='',paused=True)
            return self.sync_state
        if not self.sync_lock.acquire(False):return self.sync_state
        try:
            errors=[]
            self.sync_state=dict(self.sync_state,error='',paused=False)
            if self.cfg.get('key'):
                try:
                    self.sync_state['rows']=sync(self.cfg.get('share',DEFAULT_SHARE),self.cfg['key'],self.indexes)
                except Exception as e:errors.append('Scan reports: '+str(e))
            else:errors.append('Scan reports: pairing key not configured.')
            if self.cfg.get('workspace_key'):
                try:self._exchange()
                except Exception as e:errors.append('Workspace: '+str(e))
            else:errors.append('Workspace: pairing key not configured.')
            self.sync_state['error']=' | '.join(errors)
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
