"""Gilbert Collective desktop workspace. Preserves v0.2.6 catalogs and pairing."""
import base64, datetime as dt, json, ntpath, os, re, shutil, sqlite3, threading, time, uuid
import hashlib, stat, subprocess
from pathlib import Path
from drive_engine import APP, discover, disk_for, scan, timestamp, listify, ps, request_safe_eject, read_smart, smart_command, smart_executable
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

class BulkPhotoDecoder:
    """Reuse a single Windows image decoder for the whole offline thumbnail job."""
    def __enter__(self):
        import queue
        self.responses=queue.Queue()
        script=PREVIEW_PS.replace('$jobs=@([Console]::In.ReadToEnd() | ConvertFrom-Json)',"while($null -ne ($line=[Console]::In.ReadLine())){\n$jobs=@($line | ConvertFrom-Json)")+'\n}\n'
        encoded=base64.b64encode(script.encode('utf-16-le')).decode('ascii')
        self.proc=subprocess.Popen(['powershell.exe','-NoLogo','-NoProfile','-NonInteractive','-EncodedCommand',encoded],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='ascii',errors='replace',bufsize=1,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        def read():
            try:
                for line in self.proc.stdout:self.responses.put(line)
            finally:self.responses.put(None)
        threading.Thread(target=read,daemon=True).start()
        return self
    def decode(self,jobs):
        import queue
        if self.proc.poll() is not None:raise RuntimeError('Windows photo decoder exited.')
        self.proc.stdin.write(json.dumps(jobs,ensure_ascii=True)+'\n');self.proc.stdin.flush()
        try:line=self.responses.get(timeout=180)
        except queue.Empty:raise RuntimeError('Thumbnail decoder timed out. Restart generation to resume.')
        if line is None:raise RuntimeError('Windows photo decoder stopped.')
        return listify(json.loads(line))
    def __exit__(self,*args):
        try:self.proc.stdin.close()
        except OSError:pass
        try:self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
        self.proc.stdout.close()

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
        self.cfg=load(self.root/'sync.json',{});self.pc=load(self.root/'workstation.json',{});self.hardware={'pc':{},'disks':[]};self.cancel=threading.Event();self.lock=threading.Lock();self.sync_lock=threading.Lock();self.report_lock=threading.Lock();self.job={'state':'idle','message':'Ready to index a stable drive.'};self.sync_state={'rows':[],'error':''};self.closed=False
        self.remote=self.root/'shared-indexes';self.remote.mkdir(exist_ok=True)
        self.preview_lock=threading.Lock()
        self.inventory_lock=threading.Lock();self.inventory_stats={'cache_hits':0,'network_reads':0}
        self.inventory_last=0;self.inventory_snapshot=None;self.inventory_scope=None;self.inventory_refs={}
        self.inventory_last_user=0;self.inventory_detail_cursor=0;self.inventory_prefetch_time={}
        self.inventory_cache_lock=threading.Lock()
        threading.Thread(target=self.inventory_prefetch,daemon=True).start()
        self.smart_results={};self.smart_active=load(self.root/'smart-active.json',{});self.smart_busy=False
        self.thumbnail_job={'state':'idle'};self.thumbnail_cancel=threading.Event()
        if 'device' not in self.pc:
            self.pc['device']=str(uuid.uuid4());save(self.root/'workstation.json',self.pc)
        threading.Thread(target=self.background,daemon=True).start()
        threading.Thread(target=self.thumbnail_background,daemon=True).start()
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
    def smart_info(self):
        return dict(installed=bool(smart_executable()),results=self.smart_results.copy(),active=self.smart_active.copy(),busy=self.smart_busy)
    def smart_diagnostics(self,number,pnp,action='read'):
        if action not in ('read','short','long','abort'):raise ValueError('Unknown SMART action.')
        with self.lock:
            if self.job.get('state')=='running' or self.thumbnail_job.get('state')=='running':raise ValueError('Finish indexing or thumbnails first.')
            if not self.preview_lock.acquire(False):raise ValueError('Photo decoder busy. Retry.')
            self.smart_busy=True
            try:
                old=next((d for d in listify(self.hardware.get('disks')) if d['number']==number and d.get('pnp')==pnp and pnp),None)
                d=next((d for d in listify(discover().get('disks')) if d['number']==number and d.get('pnp')==pnp and pnp),None)
                if not old or not d or any(d.get(k)!=old.get(k) for k in ('serial','model','size','bus')):raise ValueError('Drive changed. Refresh hardware.')
                if d.get('offline'):raise ValueError('Disk is offline.')
                r=read_smart(d)
                key=pnp
                signature=[d.get(k) for k in ('serial','model','size','bus')]
                # A bridge serial may not match the actual drive. Read is permitted; tests require a verified serial.
                normalize=lambda x:re.sub('[^A-Z0-9]','',str(x or '').upper()).lstrip('0')
                serial=normalize(r.get('serial'));winserial=normalize(d.get('serial'))
                verified=bool(serial and serial==winserial and serial not in ('UNKNOWN','NONE','NA','DEFAULT','C000BBBBAAAA','1234567890') and r.get('capacity')==d.get('size'))
                r.update(disk=number,pnp=pnp,signature=signature,identity_verified=verified,read_at=timestamp())
                active=self.smart_active.get(key)
                if active and active.get('signature')==signature and r['supported'] and verified and not r['running'] and r.get('test_status') and action=='read':
                    self.smart_active.pop(key,None);save(self.root/'smart-active.json',self.smart_active)
                if action!='read':
                    if not r['supported'] or not verified:raise ValueError('SMART test requires matching drive serial and capacity. Read-only diagnostics are available.')
                    if not r['selftest_supported']:raise ValueError('This drive/adapter did not expose ATA self-test support.')
                    if action!='abort':
                        if r['running'] or key in self.smart_active:raise ValueError('A test may already be running. Refresh SMART status or abort it first.')
                        if r['passed'] is not True or d.get('health','').lower() not in ('healthy','good') or any(isinstance(r.get(k),int) and r[k]>0 for k in ('pending','uncorrectable')):raise ValueError('Recover files first. Health is not confirmed suitable for a self-test.')
                    # Save the guard before starting. If command response is lost, keep the guard.
                    self.smart_active[key]=dict(signature=signature,action=action,started=timestamp())
                    save(self.root/'smart-active.json',self.smart_active)
                    data,code=smart_command(number,r['mode'],action)
                    if code&7:raise ValueError('SMART command not confirmed. Read SMART status before removing the drive.')
                    r['messages']=[str(x.get('string',''))[:300] for x in data.get('smartctl',{}).get('messages',[])][:6]
                    r['test_status']='Abort requested; refresh to confirm' if action=='abort' else 'Test requested; refresh to confirm progress'
                self.smart_results[key]=r
                save(self.root/'smart-last.json',self.smart_results)
                return self.smart_info()
            finally:self.smart_busy=False;self.preview_lock.release()
    def eject_drive(self,disk,pnp):
        # Prevent concurrent indexing and source-photo reads throughout the Windows request.
        with self.lock:
            if self.job.get('state')=='running':raise ValueError('Indexing in progress. Eject after completion.')
            if pnp in self.smart_active or self.smart_results.get(pnp,{}).get('running'):raise ValueError('SMART self-test may be running. Refresh SMART status or abort before ejecting.')
            if not self.preview_lock.acquire(False):raise ValueError('Photo preview is reading a drive. Retry when finished.')
            try:
                old=next((d for d in listify(self.hardware.get('disks')) if d['number']==disk and d.get('pnp')==pnp and pnp),None)
                if not old:raise ValueError('Selected device identity changed. Refresh hardware.')
                fresh=discover()
                d=next((x for x in listify(fresh.get('disks')) if x['number']==disk and x.get('pnp')==pnp),None)
                if not d or any(d.get(k)!=old.get(k) for k in ('serial','model','size','bus')):raise ValueError('Drive changed. Refresh hardware and verify the selection.')
                letters={str(v.get('letter') or '').upper() for v in listify(d.get('parts'))}
                system_letter=os.environ.get('SystemDrive','C:')[:1].upper()
                if d.get('boot') is not False or d.get('system') is not False or system_letter in letters or self.root.drive[:1].upper() in letters or d.get('offline') or str(d.get('bus','')).lower() not in ('usb','1394','sd','mmc'):
                    raise ValueError('Safe eject is available only for verified external removable disks, not internal or application storage.')
                # Completed catalogs live on the workstation, not the source disk.
                # Report acceptance resolves identity while the physical drive is still present.
                checked_volumes=set()
                def check_saved(sid):
                    if not any(x[1]==sid and x[2]=='accepted' for x in self.sync_state.get('rows',[])):
                        raise ValueError('Scan report still awaiting HA acceptance. Check Synchronization before ejecting.')
                    p,_=self.find(sid)
                    if p.parent.resolve()!=self.indexes.resolve():
                        raise ValueError('Local source catalog is unavailable.')
                for r in self.catalogs():
                    if r.get('scanned_on_pc')!=self.pc.get('pc_id') or r.get('volume_letter') not in letters:continue
                    if str(r.get('serial','')).strip().casefold()!=str(d.get('serial','')).strip().casefold() or r.get('capacity_bytes')!=d.get('size') or r.get('model')!=d.get('model'):continue
                    if r['volume_letter'] in checked_volumes:continue
                    checked_volumes.add(r['volume_letter'])
                    check_saved(r['scan_id'])
                if self.job.get('disk_pnp')==pnp and self.job.get('state')=='complete':
                    check_saved(self.job.get('scan_id'))
                request_safe_eject(pnp)
                self.hardware=discover()
                if any(x.get('pnp')==pnp for x in listify(self.hardware.get('disks'))):
                    raise ValueError('Windows accepted the request but the disk is still listed. Wait for Windows safe-removal confirmation.')
                return {'ok':True,'hardware':self.hardware}
            finally:self.preview_lock.release()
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
    def _catalog_file_query(self,category,query,folder=''):
        # Treat search text literally; percent, underscore and backslash are not wildcards.
        needle='%'+str(query).replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
        params=[needle]
        if category=='errors':
            return "SELECT path,message,NULL,NULL FROM errors WHERE path LIKE ? ESCAPE '\\' ORDER BY path,rowid",params
        where="path LIKE ? ESCAPE '\\'"
        if category=='folders':where+=" AND kind='folder'"
        elif category in ('photos','videos','documents','other'):where+=' AND category=?';params.append(category)
        elif category!='all':raise ValueError('Invalid category')
        if folder:
            prefix=folder.rstrip('\\/')+'\\';where+=" AND substr(path,1,?)=? AND instr(substr(path,?), '\\')=0";params.extend([len(prefix),prefix,len(prefix)+1])
        return 'SELECT path,coalesce(category,kind),size,modified FROM entries WHERE '+where+" ORDER BY CASE WHEN kind='folder' THEN 0 ELSE 1 END,path",params
    def _file_rows(self,data,report):
        return [{'path':a,'name':ntpath.basename(a.rstrip('\\/')) or a,'type':b,'size':c,
                 'modified':dt.datetime.fromtimestamp(d).isoformat(timespec='minutes') if d else '',
                 'scan_id':report['scan_id'],'asset_id':report.get('asset_id',''),
                 'pc_id':report.get('scanned_on_pc',''),'volume_letter':report.get('volume_letter',''),
                 'scan_date':report.get('created','')} for a,b,c,d in data]
    def files(self,sid,category='all',query='',folder='',offset=0):
        p,r=self.find(sid);offset=max(0,int(offset))
        sql,params=self._catalog_file_query(category,query,folder)
        from contextlib import closing
        with closing(sqlite3.connect(p.with_suffix('.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
            return self._file_rows(db.execute(sql+' LIMIT 200 OFFSET ?',(*params,offset)).fetchall(),r)
    def files_all(self,category='all',query='',offset=0):
        """Latest completed catalog per asset/volume. Read only, bounded page, stable order."""
        offset=max(0,int(offset));sql,params=self._catalog_file_query(category,query)
        from contextlib import closing
        latest={}
        for r in sorted(self.catalogs(),key=lambda r:(r.get('created',''),r.get('scan_id','')),reverse=True):
            key=(str(r.get('asset_id','')).upper(),str(r.get('volume_letter','')).upper())
            latest.setdefault(key,r)
        rows=[];unavailable=[]
        for key,r in sorted(latest.items()):
            try:
                p,report=self.find(r['scan_id'])
                with closing(sqlite3.connect(p.with_suffix('.sqlite3').resolve().as_uri()+'?mode=ro',uri=True)) as db:
                    if offset:
                        # Count only when skipping to a later page; never load all matching paths.
                        count=db.execute('SELECT COUNT(*) FROM ('+sql.rsplit(' ORDER BY ',1)[0]+')',params).fetchone()[0]
                        if offset>=count:offset-=count;continue
                    results=db.execute(sql+' LIMIT ? OFFSET ?',(*params,201-len(rows),offset)).fetchall()
                rows.extend(self._file_rows(results,report));offset=0
                if len(rows)>200:break
            except (OSError,sqlite3.Error,ValueError):
                unavailable.append(r.get('asset_id','Unknown catalog'))
        return {'rows':rows[:200],'has_more':len(rows)>200,'catalog_count':len(latest),'unavailable':unavailable}
    def _preview_db(self):
        db=sqlite3.connect(self.root/'photo-previews.sqlite3',timeout=15)
        db.execute('CREATE TABLE IF NOT EXISTS thumbnails(key TEXT PRIMARY KEY, jpeg BLOB NOT NULL, touched REAL NOT NULL)')
        if 'pinned' not in {r[1] for r in db.execute('PRAGMA table_info(thumbnails)')}:
            db.execute('ALTER TABLE thumbnails ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0')
        cols={r[1] for r in db.execute('PRAGMA table_info(thumbnails)')}
        if 'sid' not in cols:db.execute("ALTER TABLE thumbnails ADD COLUMN sid TEXT NOT NULL DEFAULT ''")
        if 'uploaded' not in cols:db.execute('ALTER TABLE thumbnails ADD COLUMN uploaded INTEGER NOT NULL DEFAULT 0')
        db.execute('CREATE INDEX IF NOT EXISTS thumbnail_upload ON thumbnails(pinned,uploaded,sid)')
        db.commit()
        return db
    def thumbnail_progress(self):return dict(self.thumbnail_job)
    def stop_thumbnails(self):self.thumbnail_cancel.set();return True
    def start_thumbnails(self,sid):
        sid=str(uuid.UUID(sid))
        with self.lock:
            if self.job.get('state')=='running':raise ValueError('Finish indexing first.')
            if not self.preview_lock.acquire(False):raise ValueError('Photo decoder busy. Retry after the current preview.')
            try:
                p,r=self.find(sid)
                if p.parent.resolve()!=self.indexes.resolve() or r.get('scanned_on_pc')!=self.pc.get('pc_id'):raise ValueError('Connect the original drive to its scanning computer.')
                letter=str(r.get('volume_letter') or '').upper()
                valid_preview_source(r,letter)
                if self.smart_active or any(x.get('running') for x in self.smart_results.values()):raise ValueError('Finish SMART tests before generating thumbnails.')
                self.thumbnail_cancel.clear()
                self.thumbnail_job=dict(state='running',sid=sid,asset=r['asset_id'],processed=0,total=int(r['counts']['photos']),saved=0,failed=0,message='Preparing offline thumbnails')
            except Exception:
                self.preview_lock.release();raise
        def work():
            try:
                # Retain explicitly generated thumbnails outside the disposable browsing cache.
                with sqlite3.connect(p.with_suffix('.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as ix, BulkPhotoDecoder() as decoder:
                    db=self._preview_db()
                    try:
                        cursor=ix.execute("SELECT path,size,modified FROM entries WHERE kind='file' AND category='photos' ORDER BY rowid")
                        self.thumbnail_job['total']=ix.execute("SELECT count(*) FROM entries WHERE kind='file' AND category='photos'").fetchone()[0]
                        while not self.thumbnail_cancel.is_set():
                            batch=cursor.fetchmany(96)
                            if not batch:break
                            if shutil.disk_usage(self.root).free<1024**3:raise ValueError('Stopped to preserve 1 GB of local free space. Existing thumbnails retained.')
                            if self.thumbnail_job['processed']%960==0:valid_preview_source(r,letter)
                            jobs=[]
                            for path,size,modified in batch:
                                key=preview_key(sid,path)
                                if db.execute('SELECT 1 FROM thumbnails WHERE key=?',(key,)).fetchone():
                                    db.execute('UPDATE thumbnails SET pinned=CASE WHEN uploaded=1 THEN 0 ELSE 1 END,sid=? WHERE key=?',(sid,key))
                                    self.thumbnail_job['saved']+=1
                                else:
                                    try:jobs.append(dict(path=safe_preview_path(path,letter,size,modified),key=key,edge=256))
                                    except (OSError,ValueError):self.thumbnail_job['failed']+=1
                            if jobs:
                                decoded={a['key']:a for a in decoder.decode(jobs)}
                                for j in jobs:
                                    try:
                                        jpeg=base64.b64decode(decoded.get(j['key'],{}).get('jpeg',''),validate=True)
                                        if not jpeg.startswith(b'\xff\xd8') or len(jpeg)>PREVIEW_LIMIT:raise ValueError('Invalid thumbnail')
                                        db.execute('INSERT OR REPLACE INTO thumbnails(key,jpeg,touched,pinned,sid,uploaded) VALUES (?,?,?,1,?,0)',(j['key'],jpeg,time.time(),sid))
                                        self.thumbnail_job['saved']+=1
                                    except (ValueError,TypeError):self.thumbnail_job['failed']+=1
                            db.commit()
                            self.thumbnail_job['processed']+=len(batch)
                            self.thumbnail_job['message']='Generating and saving offline thumbnails'
                        self.thumbnail_job.update(state='cancelled' if self.thumbnail_cancel.is_set() else 'complete',message='Stopped; saved thumbnails retained' if self.thumbnail_cancel.is_set() else 'Offline thumbnail generation finished')
                    finally:db.close()
            except Exception as e:self.thumbnail_job.update(state='error',message=str(e))
            finally:self.preview_lock.release()
        try:threading.Thread(target=work,daemon=True).start()
        except Exception:
            self.thumbnail_job.update(state='error',message='Could not start thumbnail worker');self.preview_lock.release();raise
        return self.thumbnail_progress()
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
                if missing and self.cfg.get('workspace_key') and self.pc.get('pc_id'):
                    try:
                        shared=self.rpc('thumbnail_read',dict(pc=self.pc['pc_id'],device=self.pc['device'],sid=sid,keys=[k for _,k,_ in missing]))
                        left=[]
                        for x,k,row in missing:
                            if k in shared:
                                raw=base64.b64decode(shared[k],validate=True)
                                if not raw.startswith(b'\xff\xd8') or len(raw)>PREVIEW_LIMIT:raise ValueError('Invalid shared preview')
                                if not large:
                                    db.execute('INSERT OR IGNORE INTO thumbnails(key,jpeg,touched) VALUES (?,?,?)',(k,raw,time.time()))
                                result[x]={'path':x,'state':'cached','jpeg':shared[k],'message':'Shared HA thumbnail'}
                            else:left.append((x,k,row))
                        missing=left
                    except Exception:pass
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
                            if not large:db.execute('INSERT OR REPLACE INTO thumbnails(key,jpeg,touched) VALUES (?,?,?)',(key,jpeg,time.time()))
                            result[x]={'path':x,'state':'preview','jpeg':base64.b64encode(jpeg).decode('ascii')}
                        except (ValueError,TypeError):
                            result[x]={'path':x,'state':'unavailable','message':'Image unreadable, unsupported or decoder timed out.'}
                            if row:result[x].update(state='cached',jpeg=base64.b64encode(row[0]).decode('ascii'),message='Cached thumbnail only')
                total=db.execute('SELECT coalesce(sum(length(jpeg)),0) FROM thumbnails WHERE pinned=0').fetchone()[0]
                if total>PREVIEW_BUDGET:
                    for key,n in db.execute('SELECT key,length(jpeg) FROM thumbnails WHERE pinned=0 ORDER BY touched').fetchall():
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
                pinned,pinned_bytes=db.execute('SELECT count(*),coalesce(sum(length(jpeg)),0) FROM thumbnails WHERE pinned=1').fetchone()
                return {'count':n,'bytes':size,'limit':PREVIEW_BUDGET,'pinned':pinned,'pinned_bytes':pinned_bytes}
            finally:db.close()
    def clear_preview_cache(self):
        if not self.preview_lock.acquire(False):raise ValueError('Photo decoder busy; retry.')
        try:
            db=self._preview_db()
            try:
                db.execute('DELETE FROM thumbnails WHERE pinned=0');db.commit();db.execute('VACUUM')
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
            if self.thumbnail_job.get('state')=='running':raise ValueError('Finish or stop offline thumbnail generation first.')
            if d.get('pnp') in self.smart_active or self.smart_results.get(d.get('pnp'),{}).get('running'):raise ValueError('Finish the SMART self-test before indexing.')
            self.job={'state':'running','message':'Checking source and destination…','started':time.time(),'counts':{},'asset_id':asset,'volume_letter':letter,'model':d['model'],'pc_id':self.pc['pc_id'],'disk_pnp':d.get('pnp','')};self.cancel.clear()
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
    def _download_catalog(self,ident,sid,pages):
        import hashlib
        from sync_client import canonical
        sid=str(uuid.UUID(sid));dest=self.remote/(sid+'.sqlite3')
        with sqlite3.connect(dest) as db:
            db.execute('CREATE TABLE IF NOT EXISTS entries(path TEXT PRIMARY KEY,kind TEXT,size INTEGER,modified REAL,category TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS errors(path TEXT,message TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS progress(n integer,report text)')
            row=db.execute('select * from progress').fetchone()
            n=row[0] if row else 0
            report=json.loads(row[1]) if row else None
            for _ in range(4):
                if n>=pages:break
                part=self.rpc('catalog_read',dict(ident,sid=sid,n=n))
                if part['pages']!=pages or part['report']['scan_id']!=sid or hashlib.sha256(canonical(part['data'])).hexdigest()!=part['digest']:raise ValueError('Invalid catalog page')
                report=part['report'];entries,errors=part['data']
                db.executemany('insert into entries values(?,?,?,?,?)',entries)
                db.executemany('insert into errors values(?,?)',errors)
                n+=1
                db.execute('delete from progress')
                db.execute('insert into progress values(?,?)',(n,json.dumps(report)))
                db.commit()
            if n==pages:
                counts=report['counts']
                if db.execute('select count(*) from entries').fetchone()[0]!=counts['files']+counts['folders'] or db.execute('select count(*) from errors').fetchone()[0]!=counts['errors']:raise ValueError('Incomplete catalog')
        if n==pages:save(dest.with_suffix('.json'),report)
        return n,pages

    def _upload_catalog(self,ident,sid):
        import hashlib
        from sync_client import canonical
        p,report=self.find(sid)
        if report.get('scanned_on_pc',ident['pc'])!=ident['pc']:raise ValueError('Catalog belongs to another workstation')
        n=self.rpc('catalog_start',dict(ident,sid=sid,report=report))
        counts=report['counts']
        total=max(1,(counts['files']+counts['folders']+3999)//4000,(counts['errors']+999)//1000)
        # Seek by rowid in batches rather than rereading all previous pages.
        # OFFSET preserves the original order and page boundaries for interrupted transfers.
        with sqlite3.connect(p.with_suffix('.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
            for i in range(n,min(n+4,total)):
                data=[db.execute('select path,kind,size,modified,category from entries order by rowid limit 4000 offset ?', (i*4000,)).fetchall(),
                      db.execute('select path,message from errors order by rowid limit 1000 offset ?', (i*1000,)).fetchall()]
                digest=hashlib.sha256(canonical(data)).hexdigest()
                if self.rpc('catalog_write',dict(ident,sid=sid,n=i,data=data,digest=digest))!=i+1:raise ValueError('Page not confirmed')
                n=i+1
        return n,total

    def _exchange_thumbnails(self,ident):
        # Separate connection to committed local rows, including during generation.
        if not (self.root/'photo-previews.sqlite3').exists():
            return False
        db=self._preview_db()
        try:
            rows=db.execute("SELECT DISTINCT sid FROM thumbnails WHERE pinned=1 AND uploaded=0 AND sid<>''").fetchall()
            approved={x[1] for x in self.sync_state.get('rows',[]) if x[2]=='accepted'}
            row=next((x for x in rows if x[0] in approved),None)
            batch=db.execute("SELECT key,jpeg FROM thumbnails WHERE pinned=1 AND uploaded=0 AND sid=? LIMIT 64",(row[0],)).fetchall() if row else []
        finally:db.close()
        if not batch:return False
        sid=row[0]
        if not any(x[1]==sid and x[2]=='accepted' for x in self.sync_state.get('rows',[])):return False
        accepted=self.rpc('thumbnail_write',dict(ident,sid=sid,entries=[[k,base64.b64encode(v).decode('ascii')] for k,v in batch]))
        allowed={k for k,_ in batch}
        if not isinstance(accepted,list) or set(accepted)!=allowed:raise ValueError('Invalid thumbnail receipt')
        db=self._preview_db()
        try:
            db.executemany('UPDATE thumbnails SET uploaded=1,pinned=0 WHERE sid=? AND key=?',((sid,k) for k in accepted));db.commit()
        finally:db.close()
        return True
    def thumbnail_background(self):
        last_stats=0
        while not self.closed:
            if self.cfg.get('enabled') and self.cfg.get('workspace_key') and self.pc.get('pc_id'):
                try:
                    ident=dict(pc=self.pc['pc_id'],device=self.pc['device'])
                    if time.monotonic()-last_stats>15:
                        self.sync_state['thumbnail_library']=self.rpc('thumbnail_stats',ident);last_stats=time.monotonic()
                    sent=self._exchange_thumbnails(ident)
                    self.sync_state['thumbnail_error']=''
                    time.sleep(1 if sent else 5)
                    continue
                except Exception as e:self.sync_state['thumbnail_error']=str(e)
            time.sleep(10)
    def _exchange(self):
        import socket
        pc=self.pc.get('pc_id')
        if not pc:raise ValueError('Choose this PC in Settings')
        ident=dict(pc=pc,device=self.pc['device'])
        def heartbeat():
            reply=self.rpc('heartbeat',dict(ident,host=socket.gethostname(),state=self.job['state'],asset=self.job.get('asset_id','')))
            self.sync_state.update(peers=reply['peers'],confirmed=reply['seen'],received_at=time.time(),published=[x['sid'] for x in reply['catalogs']])
            return {x['sid']:x['pages'] for x in reply['catalogs']}
        published=heartbeat();local={x['scan_id'] for x in self.catalogs()}
        uploads=[(asset,sid) for asset,sid,status,_ in self.sync_state.get('rows',[]) if status=='accepted' and sid not in published]
        downloads=[(sid,pages) for sid,pages in published.items() if sid not in local]
        errors=[];progress=dict(self.sync_state.get('catalog_progress',{}));complete=False
        # Rotate both directions so neither a huge catalog nor a rejected transfer
        # can starve a newly indexed drive. Each catalog has its own error boundary.
        for direction,tasks in [('upload',uploads),('download',downloads)]:
            if not tasks:continue
            cursor=getattr(self,'_catalog_cursor_'+direction,0)%len(tasks)
            deadline=time.monotonic()+15
            for k in range(len(tasks)):
                idx=(cursor+k)%len(tasks);first,second=tasks[idx]
                sid=second if direction=='upload' else first
                setattr(self,'_catalog_cursor_'+direction,(idx+1)%len(tasks))
                try:
                    n,total=self._upload_catalog(ident,sid) if direction=='upload' else self._download_catalog(ident,sid,second)
                    progress[sid]=dict(direction=direction,pages=n,total=total)
                    self.sync_state['catalog_progress']=dict(progress)
                    complete=complete or (direction=='upload' and n==total)
                except Exception as e:
                    errors.append((first if direction=='upload' else sid)+' '+direction+': '+str(e))
                    progress[sid]=dict(progress.get(sid,{}),direction=direction,error=str(e))
                    self.sync_state['catalog_progress']=dict(progress)
                if time.monotonic()>deadline:break
        self.sync_state['catalog_progress']=progress
        if complete:heartbeat()
        if errors:raise ValueError(' | '.join(errors))

    def sync_now(self,retry_reviews=False):
        if not self.cfg.get('enabled'):
            self.sync_state=dict(self.sync_state,error='',paused=True)
            return self.sync_state
        # A scan completion can submit reports while another thread transfers metadata.
        report_errors=[]
        if self.report_lock.acquire(False):
            try:
                if self.cfg.get('key'):
                    try:self.sync_state['rows']=sync(self.cfg.get('share',DEFAULT_SHARE),self.cfg['key'],self.indexes,retry_reviews=retry_reviews)
                    except Exception as e:report_errors.append('Scan reports: '+str(e))
                else:report_errors.append('Scan reports: pairing key not configured.')
                self.sync_state['report_error']=' | '.join(report_errors)
            finally:self.report_lock.release()
        if not self.sync_lock.acquire(False):return self.sync_state
        try:
            self.sync_state['paused']=False
            errors=[self.sync_state.get('report_error','')]
            if self.cfg.get('workspace_key'):
                try:self._exchange()
                except Exception as e:errors.append('Workspace: '+str(e))
            else:errors.append('Workspace: pairing key not configured.')
            self.sync_state['error']=' | '.join(x for x in errors if x)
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
        atomic(target,signed(key,req));end=time.monotonic()+(12 if action in ('inventory','item','inventory_details','inventory_images','inventory_prefetch_details','inventory_prefetch_images','photo','photo_thumbs') else 60)
        while time.monotonic()<end:
            if response.exists():
                ack=verified(key,json.loads(response.read_text(encoding='utf-8')))
                if ack.get('id')!=rid:raise ValueError('Unexpected workspace response.')
                response.unlink()
                if not ack.get('ok'):raise ValueError(ack.get('error','Request rejected'))
                return ack.get('data')
            time.sleep(.25)
        raise TimeoutError('No HA confirmation. For a save or print, check inventory or queue before retrying.')
    def family_requests(self,d):
        return self._read_rpc("family_requests",d) if d.get("op") in ("list","context") else self.rpc("family_requests",d)
    def _inventory_dir(self):
        # Cache isolation across households / server pairing changes.
        key=self.cfg.get('workspace_key','')
        if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('Pair the workspace first.')
        scope=hashlib.sha256((key+'|'+str(self.cfg.get('share',DEFAULT_SHARE)).lower()).encode()).hexdigest()[:24]
        folder=self.root/'inventory-media-v2'/scope
        folder.mkdir(parents=True,exist_ok=True)
        if scope!=self.inventory_scope:
            self.inventory_scope=scope;self.inventory_snapshot=load(folder/'inventory.json',None)
            self.inventory_refs={}
            self.inventory_last=0
            if self.inventory_snapshot:self._index_photo_refs(self.inventory_snapshot.get('items',[]))
        return folder
    def _index_photo_refs(self,items):
        for i in items:
            for ref in i.get('photo_refs',[]):
                if re.fullmatch('[a-f0-9]{32}',str(ref.get('token',''))):
                    self.inventory_refs[int(ref['id'])]=ref['token']
    def _read_rpc(self,action,args=None):
        # Existing managed launchers serialize RPC inside their update gate.
        # Independent, read-only requests need not wait for catalog writes.
        if getattr(self,'updating',False) or self.closed:raise ValueError('Application is closing or updating.')
        t=time.monotonic()
        try:return Workspace.rpc(self,action,args)
        finally:
            self.inventory_stats['network_reads']+=1
            self.inventory_stats['last_network_ms']=round((time.monotonic()-t)*1000)
    def inventory_cached(self):
        self._inventory_dir()
        if not self.inventory_snapshot:return {'items':[],'categories':[],'offline':True}
        return dict(self.inventory_snapshot,offline=not self.inventory_last or time.monotonic()-self.inventory_last>45)
    def inventory(self):
        folder=self._inventory_dir()
        self.inventory_last_user=time.monotonic()
        if not self.inventory_lock.acquire(False):return self.inventory_cached()
        try:
            try:
                data=self._read_rpc('inventory')
                if folder!=self._inventory_dir():raise ValueError('Pairing changed.')
                old=self.inventory_snapshot
                self.inventory_snapshot=data;self.inventory_refs={};self._index_photo_refs(data.get('items',[]))
                if old!=data:save(folder/'inventory.json',data)
                self.inventory_last=time.monotonic()
                return data
            except (OSError,ValueError,TimeoutError) as e:
                data=self.inventory_cached()
                if not data.get('items'):raise
                return dict(data,offline=True,reason=str(e))
        finally:self.inventory_lock.release()
    def _detail_path(self,folder,ident):
        return folder/('item-'+hashlib.sha256(str(ident).encode()).hexdigest()+'.json')
    def item_cached(self,ident):
        folder=self._inventory_dir();return load(self._detail_path(folder,ident),None)
    def _save_detail(self,folder,ident,data):
        if folder!=self._inventory_dir():return
        save(self._detail_path(folder,ident),data)
        self._index_photo_refs([{'photo_refs':data.get('photos',[])}])
    def item(self,ident):
        self.inventory_last_user=time.monotonic();folder=self._inventory_dir()
        try:
            data=self._read_rpc('item',{'id':ident});self._save_detail(folder,ident,data);return data
        except (OSError,TimeoutError,ValueError):
            data=self.item_cached(ident)
            if data:return dict(data,offline=True)
            raise
    def _photo_path(self,folder,token,large=False):
        if not re.fullmatch('[a-f0-9]{32}',str(token)):raise ValueError('Not a valid photo identity')
        return folder/(('full-' if large else 'thumb-')+token+'.b64')
    def _media_cached(self,folder,ident,large=False):
        token=self.inventory_refs.get(int(ident))
        if not token:return None
        path=self._photo_path(folder,token,large)
        try:
            data=path.read_text(encoding='ascii')
            if len(data)>8_000_000:return None
            self.inventory_stats['cache_hits']+=1
            if large:
                try:os.utime(path,None)
                except OSError:pass
            return data
        except (OSError,ValueError):return None
    def _put_media(self,folder,token,data,large=False):
        if folder!=self._inventory_dir() or not isinstance(data,str) or len(data)>8_000_000:return
        if shutil.disk_usage(folder).free<1024**3:return
        raw=base64.b64decode(data,validate=True)
        if not raw.startswith(b'\xff\xd8'):return
        path=self._photo_path(folder,token,large)
        tmp=path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
        try:
            tmp.write_text(data,encoding='ascii');os.replace(tmp,path)
        finally:
            if tmp.exists():tmp.unlink()
    def photo_thumbs_cached(self,ids):
        folder=self._inventory_dir()
        return {str(i):data for i in ids if (data:=self._media_cached(folder,i))}
    def _get_media(self,ids,large=False,prefetch=False):
        folder=self._inventory_dir();result={};missing=[];legacy=[]
        for i in dict.fromkeys(int(x) for x in ids):
            data=self._media_cached(folder,i,large)
            if data:result[str(i)]=data
            elif i in self.inventory_refs:missing.append({'id':i,'token':self.inventory_refs[i]})
            else:legacy.append(i)
        if missing:
            received=self._read_rpc('inventory_prefetch_images' if prefetch else 'inventory_images',{'refs':missing,'large':large})
            for ref in missing:
                if ref['token'] in received:
                    data=received[ref['token']]
                    self._put_media(folder,ref['token'],data,large)
                    if self.inventory_refs.get(ref['id'])==ref['token']:result[str(ref['id'])]=data
        if legacy and not prefetch:
            # Compatibility with pre-0.4.6 HA: don't persist unversioned photographs.
            if large:result[str(legacy[0])]=self._read_rpc('photo',{'id':legacy[0]})
            else:result.update(self._read_rpc('photo_thumbs',{'ids':legacy}))
        return result
    def photo(self,ident):
        self.inventory_last_user=time.monotonic()
        data=self._get_media([ident],True).get(str(ident))
        if not data:raise ValueError('Original photo not cached or available. Refresh inventory.')
        return data
    def photo_thumbs(self,ids):
        self.inventory_last_user=time.monotonic()
        return self._get_media(ids)
    def inventory_cache_info(self):
        folder=self._inventory_dir();files=list(folder.glob('*.b64'))
        return dict(self.inventory_stats,thumbnails=sum(p.name.startswith('thumb-') for p in files),originals=sum(p.name.startswith('full-') for p in files),bytes=sum(p.stat().st_size for p in files if p.exists()))
    def inventory_prefetch(self):
        while not self.closed:
            time.sleep(3)
            if not self.cfg.get('enabled') or not self.cfg.get('workspace_key') or self.job.get('state')=='running' or getattr(self,'updating',False):continue
            try:
                folder=self._inventory_dir()
                if shutil.disk_usage(folder).free<1024**3:continue
                if not self.inventory_snapshot or not self.inventory_last:continue
                # Do not compete with foreground requests; distinct server lane.
                if time.monotonic()-self.inventory_last_user<2:continue
                items=self.inventory_snapshot.get('items',[])
                missing=[r['id'] for i in items for r in i.get('photo_refs',[]) if r.get('token') and not self._photo_path(folder,r['token']).exists()][:12]
                if missing:self._get_media(missing,prefetch=True)
                # Cache full record data, separately from photographs.
                stale=[i['id'] for i in items if time.monotonic()-self.inventory_prefetch_time.get(i['id'],-100000)>300][:6]
                if stale:
                    result=self._read_rpc('inventory_prefetch_details',{'ids':stale})
                    for ident,data in result.items():
                        self._save_detail(folder,ident,data);self.inventory_prefetch_time[ident]=time.monotonic()
                # Preserve space: only remove old originals, not inventory metadata.
                originals=sorted(folder.glob('full-*.b64'),key=lambda p:p.stat().st_mtime)
                size=sum(p.stat().st_size for p in originals)
                while originals and (size>2*1024**3 or shutil.disk_usage(folder).free<1024**3):
                    old=originals.pop(0);size-=old.stat().st_size;old.unlink(missing_ok=True)
            except Exception:time.sleep(6)
    def print_bulk(self,ids):return self.rpc('bulk_print',{'items':ids})
    def label(self,ident):return self.rpc('label',{'id':ident})
    def print_label(self,ident,scan_id=''):return self.rpc('print',{'id':ident,'scan_id':scan_id})
    def save_item(self,data):return self.rpc('edit' if data.get('id') else 'register',data)
    def analyze(self,data):return self.rpc('analyze',data)
    def resolve(self,sid):
        _,report=self.find(sid);return self.rpc('approve_scan',{'report':report})

if __name__=='__main__':
    try:import webview
    except ImportError:raise SystemExit('Install the desktop interface first: python -m pip install pywebview')
    api=Workspace();window=webview.create_window('The Gilbert Collective',html=Path(__file__).with_name('workspace.html').read_text(encoding='utf-8'),js_api=api,width=1360,height=850,min_size=(980,650))
    def closing():
        return api.job.get('state')!='running' and api.thumbnail_job.get('state')!='running'
    window.events.closing += closing
    webview.start(gui='edgechromium' if os.name=='nt' else None); api.closed=True;api.cancel.set()
