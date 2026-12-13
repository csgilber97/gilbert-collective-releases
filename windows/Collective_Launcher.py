"""Gilbert Collective managed Windows launcher, 0.2.8.
Only program files are managed; existing DesktopPreview data is untouched.
"""
import hashlib, json, os, re, shutil, sys, tempfile, threading, urllib.request
from pathlib import Path

VERSION = '0.2.8'
ORIGIN = 'https://raw.githubusercontent.com/csgilber97/gilbert-collective-releases/main/windows/'
FILES = ('Gilbert_Collective.py','drive_engine.py','sync_client.py','workspace.html','requirements.txt','README.txt')
REQUIRED = FILES[:5]
BASE_HASHES = ('e3d8ca8b8fb4ebaea4e99740d3503dda69c2147435866c5a8d51398f847b8062','51b18c10cbdb9c4f94d1c809e60ebee18c2bdfbe3ebdfe9c2145c75faed9cae5','d1616f5b79f1169cad8a51f06b79f6ff9234427f9a90881b2f7593d0c2401a09','f0e488987b175008be84e0059a648e2d63cbcaa71995508164230f6aad2a8e67','6c6730c421192844f9f7c10afb0aed29c19552a59179d9018234269703ea8b51')
ROOT = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'GilbertCollective' / 'ManagedDesktop'

def version(v):
    if not isinstance(v,str) or not re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}', v):
        raise ValueError('Invalid release version.')
    return tuple(map(int,v.split('.')))

def download(path, limit):
    # Fixed trusted repository; do not accept URLs supplied by manifests.
    url = ORIGIN + path
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'GilbertCollective-Updater/1'}),timeout=20) as r:
        if r.geturl() != url: raise ValueError('Unexpected update redirect.')
        data = r.read(limit+1)
    if len(data)>limit: raise ValueError('Update file exceeds size limit.')
    return data

class Manager:
    def __init__(self, root=ROOT, source=None):
        self.root=Path(root); self.versions=self.root/'versions'; self.versions.mkdir(parents=True,exist_ok=True)
        self.pointer=self.root/'active.json'; self.source=Path(source or Path(__file__).resolve().parent)
        self.lock=threading.Lock()
        if not self.pointer.exists():
            for name,digest in zip(REQUIRED,BASE_HASHES):
                p=self.source/name
                if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
                    raise ValueError('Place the launcher beside the original Desktop 0.2.7 files: '+name)
            self.stage(VERSION,self.source,{})
            self.activate(VERSION,None)
        self.state=json.loads(self.pointer.read_text(encoding='utf-8'))
        self.active=self.state['active']; version(self.active)
        self.validate(self.versions/self.active)

    def validate(self,p):
        for name in REQUIRED:
            if not (p/name).is_file(): raise ValueError('Missing program file: '+name)
        for name in FILES[:3]: compile((p/name).read_bytes(),name,'exec')

    def stage(self,v,source,patch):
        version(v); dest=self.versions/v
        if dest.exists():
            self.validate(dest)
            for name in FILES:
                expected=patch.get(name)
                if expected is None and (source/name).is_file(): expected=(source/name).read_bytes()
                if expected is not None and (not (dest/name).is_file() or (dest/name).read_bytes()!=expected):
                    raise ValueError('A different copy of version '+v+' already exists; contact support.')
            return
        temp=Path(tempfile.mkdtemp(prefix='.stage-',dir=self.versions))
        try:
            for name in FILES:
                if name in patch: (temp/name).write_bytes(patch[name])
                elif (source/name).is_file(): shutil.copyfile(source/name,temp/name)
            self.validate(temp); temp.rename(dest)
        finally:
            if temp.exists(): shutil.rmtree(temp)

    def activate(self,v,previous):
        version(v); self.validate(self.versions/v)
        if previous is not None: version(previous)
        temp=self.pointer.with_suffix('.tmp')
        with temp.open('w',encoding='utf-8') as f:
            json.dump({'active':v,'previous':previous},f); f.flush(); os.fsync(f.fileno())
        os.replace(temp,self.pointer)

    def manifest(self):
        m=json.loads(download('updates/stable.json',65536))
        if m.get('schema')!=1: raise ValueError('Unsupported release manifest.')
        v=m['version']; version(v)
        if not isinstance(m.get('files'),dict): raise ValueError('Invalid release file list.')
        for n,h in m['files'].items():
            if n not in FILES or not isinstance(h,str) or not re.fullmatch('[0-9a-f]{64}',h): raise ValueError('Invalid release file or checksum.')
        return m

    def check(self):
        m=self.manifest(); v=m['version']; newer=version(v)>version(self.active)
        return {'current':self.active,'latest':v,'available':newer,'notes':str(m.get('notes',''))[:4000], 'previous':self.state.get('previous')}

    def install(self,expected):
        with self.lock:
            m=self.manifest(); v=m['version']
            if v!=expected or version(v)<=version(self.active): raise ValueError('Release changed; check again.')
            if m.get('base') is None:
                if not all(n in m['files'] for n in REQUIRED): raise ValueError('Full release is missing program files.')
            elif m.get('base')!=self.active: raise ValueError('This release needs another base version. Use the matching installer.')
            if not m['files']: raise ValueError('Release contains no update files.')
            patch={}
            for name,digest in m['files'].items():
                data=download('updates/'+v+'/'+name,16*1024*1024)
                if hashlib.sha256(data).hexdigest()!=digest: raise ValueError('Checksum failed: '+name)
                patch[name]=data
            self.stage(v,self.versions/self.active,patch)
            return v

UI = r'''<style>#gcUpdates{position:fixed;right:18px;bottom:18px;z-index:1000;background:#152532;color:#e7f1f5;border:1px solid #405560;padding:9px 12px;border-radius:10px;box-shadow:0 4px 18px #0005;font:13px system-ui}#gcUpdates button{margin-left:8px;padding:7px 10px}#gcUpdateText{max-width:460px;white-space:pre-wrap}#gcUpdates[hidden]{display:none}</style><div id="gcUpdates"><span id="gcVersion"></span><button id="gcCheck" type="button">Check for updates</button><button id="gcInstall" hidden type="button">Install &amp; restart</button><button id="gcRollback" hidden type="button">Roll back</button><div id="gcUpdateText" role="status"></div></div><script>(()=>{const $=id=>document.getElementById(id);let latest='';const msg=t=>$('gcUpdateText').textContent=String(t);const busy=b=>{for(const n of ['gcCheck','gcInstall','gcRollback'])$(n).disabled=b};const run=async f=>{busy(true);try{await f()}catch(e){msg(e.message||e)}finally{busy(false)}};window.addEventListener('pywebviewready',()=>run(async()=>{const s=await pywebview.api.update_info();$('gcVersion').textContent='Desktop '+s.current;$('gcRollback').hidden=!s.previous}));$('gcCheck').onclick=()=>run(async()=>{msg('Checking GitHub…');const s=await pywebview.api.check_update();latest=s.latest;$('gcInstall').hidden=!s.available;msg(s.available?'Version '+s.latest+' available. '+s.notes:'You are up to date.')});$('gcInstall').onclick=()=>run(async()=>{if(!confirm('Install '+latest+' and restart? Your catalogs and settings are retained.'))return;msg('Downloading and verifying…');await pywebview.api.install_update(latest);msg('Ready to restart.')});$('gcRollback').onclick=()=>run(async()=>{if(confirm('Return to the previous program version? Your data will not be rolled back.'))await pywebview.api.rollback_update()})})();</script>'''

def main():
    if os.name!='nt': raise SystemExit('This launcher is for Windows.')
    import msvcrt
    ROOT.mkdir(parents=True,exist_ok=True)
    instance=(ROOT/'instance.lock').open('a+b'); instance.seek(0); instance.write(b'0'); instance.flush(); instance.seek(0)
    try: msvcrt.locking(instance.fileno(),msvcrt.LK_NBLCK,1)
    except OSError: raise SystemExit('Close the other managed Gilbert Collective window first.')
    manager=Manager(); sys.path.insert(0,str(manager.versions/manager.active))
    import webview
    from Gilbert_Collective import Workspace
    class Managed(Workspace):
        def __init__(self):
            self.pending=None; self.updating=False; self.update_gate=threading.Lock(); super().__init__()
        def update_info(self): return {'current':manager.active,'previous':manager.state.get('previous')}
        def check_update(self): return manager.check()
        def start_scan(self,disk,letter,asset):
            with self.update_gate:
                if self.updating: raise ValueError('Finish or cancel the application update before scanning.')
                return super().start_scan(disk,letter,asset)
        def rpc(self,action,args=None):
            with self.update_gate:
                if self.updating: raise ValueError('An application update is in progress.')
                return super().rpc(action,args)
        def install_update(self,expected):
            with self.update_gate:
                if self.updating or self.job.get('state')=='running': raise ValueError('Finish the drive scan before updating.')
                self.updating=True
            try:
                self.pending=manager.install(expected); window.destroy()
            except Exception:
                self.pending=None; self.updating=False; raise
        def rollback_update(self):
            with self.update_gate:
                if self.updating or self.job.get('state')=='running': raise ValueError('Finish the scan first.')
                v=manager.state.get('previous')
                if not v: raise ValueError('No previous version available.')
                version(v); manager.validate(manager.versions/v); self.updating=True; self.pending=v
            try: window.destroy()
            except Exception:
                self.pending=None; self.updating=False; raise
    api=Managed(); html=(manager.versions/manager.active/'workspace.html').read_text(encoding='utf-8')
    if '</body>' not in html: raise ValueError('Desktop UI is incomplete.')
    window=webview.create_window('The Gilbert Collective '+manager.active,html=html.replace('</body>',UI+'</body>',1),js_api=api,width=1360,height=850,min_size=(980,650))
    def closing(): return api.job.get('state')!='running' and (not api.updating or api.pending is not None)
    window.events.closing+=closing
    webview.start(gui='edgechromium'); api.closed=True; api.cancel.set()
    if api.pending:
        manager.activate(api.pending,manager.active)
        instance.seek(0); msvcrt.locking(instance.fileno(),msvcrt.LK_UNLCK,1); instance.close()
        os.execv(sys.executable,[sys.executable,str(Path(__file__).resolve())])

if __name__=='__main__': main()
