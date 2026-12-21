"""Stem Studio updater for approved HTTPS Preview releases; no automatic installs."""
import hashlib
from contextlib import contextmanager
from functools import wraps
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

## The user-approved public release channel. Only application files are served.
PREVIEW_MANIFEST_URL = "https://raw.githubusercontent.com/csgilber97/gilbert-collective-releases/main/stem-studio/preview/release-manifest.json"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_FILES = 100
MANIFEST = 'release-manifest.json'
LOCAL = 'installed_release.json'
ALLOWED = re.compile(r'(?:[A-Za-z0-9_][A-Za-z0-9_-]*\.py|README\.txt|Launch_Stem_Studio\.cmd|installed_release\.json)\Z')
RESERVED = {LOCAL, MANIFEST}


def run(args, cwd=None, timeout=180):
    p = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if p.returncode:
        raise RuntimeError(p.stderr.decode('utf-8', 'replace').strip() or 'Command failed')
    return p.stdout


def atomic(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.update-')
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_json(path, obj):
    atomic(path, json.dumps(obj, indent=2).encode())


def version(root):
    p = Path(root) / LOCAL
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {'sequence': 2, 'version': 'Preview 2'}


def validate(m, channel="preview"):
    if not isinstance(m, dict):
        raise ValueError('Invalid update manifest')
    if m.get('schema') != 1 or m.get('approved') is not True or channel not in ('preview','development','stable') or m.get('channel') != channel:
        raise ValueError('Not an approved Preview release manifest')
    if type(m.get('sequence')) is not int or m['sequence'] < 1 or not isinstance(m.get('version'), str):
        raise ValueError('Invalid release version')
    files = m.get('files')
    if not isinstance(files, dict) or not {'app.py', 'studio_updates.py'} <= files.keys() or len(files) > MAX_FILES:
        raise ValueError('Release must include application and updater')
    seen = set()
    for name, digest in files.items():
        if not isinstance(name, str) or not ALLOWED.fullmatch(name) or name.lower() in RESERVED or name.lower() in seen:
            raise ValueError('Unsafe or duplicate release filename: ' + str(name))
        if re.fullmatch(r'(?:con|prn|aux|nul|com[1-9]|lpt[1-9])', name.split('.')[0], re.I):
            raise ValueError('Reserved Windows device name: ' + name)
        if not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Invalid checksum for ' + name)
        seen.add(name.lower())
    imports = m.get('required_imports', [])
    if not isinstance(imports, list) or any(not isinstance(x, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.]*', x) for x in imports):
        raise ValueError('Invalid dependency list')
    return m


def verify(stage, m, channel="preview"):
    validate(m, channel)
    for name, digest in m['files'].items():
        data = (Path(stage)/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError('Checksum mismatch: ' + name)
        if name.endswith('.py'):
            compile(data, name, 'exec')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def manifest_location(value):
    if not isinstance(value, str) or not value or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        raise ValueError('An approved HTTPS update manifest is required')
    p = urlsplit(value)
    if (p.scheme != 'https' or not p.hostname or p.username is not None or
            p.password is not None or p.query or p.fragment or '\\' in p.path or
            not p.path.endswith('/' + MANIFEST)):
        raise ValueError('Invalid HTTPS update manifest URL')
    # Payload names are validated below. They are files beside the manifest,
    # never arbitrary destinations supplied in the manifest.
    return value.rsplit('/', 1)[0] + '/'


def bounded_read(opener, url, limit):
    req = Request(url, headers={'Accept-Encoding': 'identity', 'User-Agent': 'Stem-Studio-Updater/1'})
    with opener.open(req, timeout=20) as response:
        if response.geturl() != url or response.getcode() != 200:
            raise ValueError('Unexpected update response or redirect')
        length = response.headers.get('Content-Length')
        if length is not None and (not length.isdecimal() or int(length) > limit):
            raise ValueError('Update response is too large')
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Update response is too large')
        return data


def reject_duplicate_fields(items):
    values = {}
    for k, v in items:
        if k in values:
            raise ValueError('Duplicate update manifest field: ' + k)
        values[k] = v
    return values


def check(root, *, manifest_url=None, opener=None, channel="preview"):
    # The alternate URL and opener are explicit injection points for QA only.
    feeds={'development':None,'preview':PREVIEW_MANIFEST_URL,'stable':None}
    url = feeds[channel] if manifest_url is None else manifest_url
    if url is None:
        raise RuntimeError('The approved ' + channel + ' download channel is not configured for this build.')
    payload_base = manifest_location(url)
    opener = opener or build_opener(NoRedirect())
    manifest = bounded_read(opener, url, MAX_MANIFEST_BYTES)
    m = validate(json.loads(manifest, object_pairs_hook=reject_duplicate_fields),channel)
    if m['sequence'] <= version(root)['sequence']:
        return None
    # Origin provenance is local metadata, not an untrusted manifest commit.
    m.pop('commit', None)
    m['manifest_url'] = url
    stage = Path(tempfile.mkdtemp(prefix='stem-release-'))
    try:
        total = 0
        for name, digest in m['files'].items():
            remaining = min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - total)
            data = bounded_read(opener, payload_base + name, remaining)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError('Checksum mismatch: ' + name)
            (stage/name).write_bytes(data)
            total += len(data)
        verify(stage, m, channel)
        write_json(stage/MANIFEST, m)
        return stage, m
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def journal_dir(root):
    p = Path(root)/'_studio_update_backups'
    p.mkdir(exist_ok=True)
    return p


def snapshot(root, names):
    root = Path(root)
    b = journal_dir(root)/uuid.uuid4().hex
    b.mkdir()
    state = {'files': {}, 'status': 'pending'}
    for name in sorted(set(names)):
        src = root/name
        state['files'][name] = src.is_file()
        if src.is_file():
            shutil.copy2(src, b/name)
    write_json(b/'journal.json', state)
    return b, state


def restore(root, b, state):
    root = Path(root)
    for name, existed in state['files'].items():
        if not ALLOWED.fullmatch(name) or name == MANIFEST:
            raise ValueError('Unsafe backup entry')
        if existed:
            atomic(root/name, (b/name).read_bytes())
        else:
            (root/name).unlink(missing_ok=True)


def backups(root):
    out = []
    for b in journal_dir(root).iterdir():
        j = b/'journal.json'
        if j.is_file():
            out.append((b, json.loads(j.read_text(encoding='utf-8'))))
    return sorted(out, key=lambda x: (x[0]/'journal.json').stat().st_mtime, reverse=True)


@contextmanager
def installation_lock(root):
    # The OS releases the advisory lock on process exit, including a crash.
    with (Path(root)/'.studio-update.lock').open('a+b') as f:
        if not f.tell():
            f.write(b'0')
            f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('Another update is in progress') from exc
        yield


def exclusive(fn):
    @wraps(fn)
    def run_locked(root,*args,**kwargs):
        with installation_lock(root):
            return fn(root,*args,**kwargs)
    return run_locked


@exclusive
def apply(root, stage):
    root, stage = Path(root), Path(stage)
    m = json.loads((stage/MANIFEST).read_text(encoding='utf-8'))
    verify(stage, m, m.get("channel"))
    if m['sequence'] <= version(root)['sequence']:
        raise ValueError('Release is not newer than installed version')
    if any(s['status']=='pending' for _, s in backups(root)):
        raise RuntimeError('An interrupted update needs recovery before another installation.')
    # Do not modify the shared environment: fail before changing code if dependencies are missing.
    imports = m.get('required_imports', [])
    if imports:
        run([sys.executable, '-c', 'import importlib,sys; [importlib.import_module(x) for x in sys.argv[1:]]', *imports], root)
    b, s = snapshot(root, [*m['files'], LOCAL])
    try:
        for name in m['files']:
            atomic(root/name, (stage/name).read_bytes())
        write_json(root/LOCAL, {'sequence':m['sequence'], 'version':m['version'], 'manifest_url':m.get('manifest_url')})
        s['status']='complete'
        write_json(b/'journal.json', s)
    except BaseException:
        restore(root, b, s)
        s['status']='reverted'
        write_json(b/'journal.json', s)
        raise
    return b


@exclusive
def rollback(root):
    for b, s in backups(root):
        if s['status'] in ('pending', 'complete'):
            restore(root, b, s)
            s['status']='reverted'
            write_json(b/'journal.json', s)
            return
    raise RuntimeError('No updater backup is available')


def smoke_application(stage, root):
    """Validate the real Qt workspace before replacing installed files."""
    stage, root = Path(stage), Path(root)
    with tempfile.TemporaryDirectory(prefix='stem-smoke-') as profile:
        # No real library, saved sessions, devices or project files are opened.
        script = """import os, sys
from pathlib import Path
os.environ['QT_QPA_PLATFORM']='offscreen'
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
QSettings.setDefaultFormat(QSettings.IniFormat)
for scope in (QSettings.UserScope,QSettings.SystemScope):
    QSettings.setPath(QSettings.IniFormat,scope,sys.argv[1])
import studio
studio.ROOT=Path(sys.argv[1])/'profile'
studio.models.gpu=lambda: ''
app=QApplication([])
window=studio.Studio()
assert window.nav.count() >= 10
assert any(window.nav.item(i).text()=='Mastering Studio' for i in range(window.nav.count()))
window.close()
"""
        # -B prevents stale bytecode in the payload.
        py = sys.executable
        if os.name=='nt' and Path(py).name.lower()=='pythonw.exe':
            py=str(Path(py).with_name('python.exe'))
        # Local subprocess env, not a persistent runtime change.
        binpath=root.parent/'ffmpeg'/'bin'
        env=os.environ.copy()
        env['PATH']=str(binpath)+os.pathsep+env.get('PATH','')
        env.pop('PYTHONHOME',None); env.pop('PYTHONPATH',None)
        env['PYTHONNOUSERSITE']='1'
        p=subprocess.run([py,'-B','-c',script,profile],cwd=stage,env=env,
                         capture_output=True,timeout=120,
                         creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if p.returncode:
            raise RuntimeError('New workspace startup test failed: '+p.stderr.decode('utf-8','replace')[-1800:])


def handoff(app, action, stage=None):
    from tkinter import messagebox
    if app.busy:
        messagebox.showinfo('Updates', 'Finish the active job first.')
        return
    if not messagebox.askyesno('Restart Stem Studio', 'Save your current session and close any other Stem Studio windows first. Close this window and '+('install the approved update' if action=='install' else 'restore the previous code')+' now?'):
        if stage: shutil.rmtree(stage, ignore_errors=True)
        return
    root = Path(__file__).resolve().parent
    restart(app, action, stage, root)


def restart(app, action, stage, root):
    helper = Path(tempfile.mkdtemp(prefix='stem-updater-'))/'studio_updates.py'
    shutil.copy2(__file__, helper)
    if app.close() is False:
        shutil.rmtree(helper.parent, ignore_errors=True)
        if stage: shutil.rmtree(stage, ignore_errors=True)
        raise RuntimeError("Stem Studio did not close. Finish active work first.")
    subprocess.Popen([sys.executable, str(helper), action, str(root), str(stage or ''), str(os.getpid())], cwd=root,
                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def show(app):
    from tkinter import messagebox
    import tkinter as tk
    from tkinter import ttk
    root = Path(__file__).resolve().parent
    w = tk.Toplevel(app)
    w.title('Stem Studio | Updates')
    w.transient(app)
    f = ttk.Frame(w, padding=18); f.pack(fill='both', expand=True)
    ttk.Label(f, text='STEM STUDIO UPDATES', style='Accent.TLabel').pack(anchor='w')
    ttk.Label(f, text='Installed: '+version(root)['version']+'  •  Approved Preview channel').pack(anchor='w', pady=8)
    ttk.Label(f, text='Approved HTTPS releases • No Git required • No automatic installs', wraplength=420).pack(anchor='w')
    def checked(result):
        if result is None:
            messagebox.showinfo('Stem Studio', 'No newer approved Preview release is available.')
            return
        stage, m = result
        if messagebox.askyesno('Update available', m['version']+'\n\n'+str(m.get('notes',''))[:1500]+'\n\nInstall this release?'):
            handoff(app, 'install', stage)
        else:
            shutil.rmtree(stage, ignore_errors=True)
    def start():
        if app.busy:
            messagebox.showinfo('Updates', 'Finish the active job first.'); return
        w.destroy()
        app.job('Checking approved HTTPS releases', lambda:check(root), checked)
    ttk.Button(f, text='Check for updates', command=start).pack(fill='x', pady=(14,5))
    ttk.Button(f, text='Restore previous version', command=lambda:(w.destroy(),handoff(app,'rollback'))).pack(fill='x', pady=5)
    ttk.Button(f, text='Close', command=w.destroy).pack(fill='x', pady=5)


def wait_parent(pid):
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]; k.OpenProcess.restype=wintypes.HANDLE
        k.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]; k.WaitForSingleObject.restype=wintypes.DWORD
        k.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=k.OpenProcess(0x00100000, False, pid)
        if handle:
            try:
                if k.WaitForSingleObject(handle, 30000)!=0: raise RuntimeError('Stem Studio is still running. Close it and try again.')
            finally: k.CloseHandle(handle)
        elif ctypes.get_last_error()!=87:
            raise RuntimeError('Could not verify that Stem Studio has closed.')


def main():
    import tkinter as tk
    from tkinter import messagebox
    action, root, stage, pid = sys.argv[1:]
    root=Path(root)
    ui=tk.Tk(); ui.withdraw()
    can_restart=False
    try:
        wait_parent(int(pid))
        can_restart=True
        if action=='install':
            m=json.loads((Path(stage)/MANIFEST).read_text(encoding='utf-8'))
            verify(Path(stage),m,m['channel'])
            smoke_application(Path(stage),root)
            apply(root, Path(stage))
        elif action=='rollback': rollback(root)
        else: raise ValueError('Unknown update action')
        messagebox.showinfo('Stem Studio', 'Operation complete. Restarting Stem Studio.')
    except Exception as e:
        messagebox.showerror('Stem Studio update', str(e))
    finally:
        if stage: shutil.rmtree(stage, ignore_errors=True)
        ui.destroy()
    if can_restart:
        launcher = root.parent/'StemStudio.exe'
        args = [str(launcher)] if os.name == 'nt' and launcher.is_file() else [sys.executable, str(root/'app.py')]
        subprocess.Popen(args, cwd=root, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

if __name__=='__main__': main()
