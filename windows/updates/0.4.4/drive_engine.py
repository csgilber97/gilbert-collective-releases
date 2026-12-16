"""The Gilbert Collective - Windows indexing development preview.
No source-file modifications; metadata indexing only. Not a SMART test or recovery tool.
"""
import datetime as dt
import json
import os
import queue
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import uuid
import time
from sync_client import sync
from pathlib import Path

APP = Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'GilbertCollective' / 'DesktopPreview'
CATS = {'photos':set('.jpg .jpeg .png .heic .heif .gif .bmp .tif .tiff .webp .raw .cr2 .cr3 .nef .arw .dng'.split()),
        'videos':set('.mp4 .mov .avi .mkv .wmv .m4v .mts .m2ts .3gp .mpg .mpeg .vob .webm'.split()),
        'documents':set('.pdf .doc .docx .xls .xlsx .ppt .pptx .txt .rtf .csv .odt .ods .docm .xlsm'.split())}
def category(path):
    ext=Path(path).suffix.lower()
    return next((k for k,v in CATS.items() if ext in v),'other')
def timestamp(): return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')
def gb(n): return '—' if n is None else f'{n/1e9:,.1f} GB'
def ps(code):
    if sys.platform!='win32': raise RuntimeError('Windows hardware discovery requires Windows.')
    r=subprocess.run(['powershell.exe','-NoLogo','-NoProfile','-NonInteractive','-Command',"$ErrorActionPreference='Stop'; "+code],capture_output=True,text=True,errors='replace',timeout=60,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if r.returncode: raise RuntimeError(r.stderr.strip() or 'PowerShell hardware discovery failed.')
    return json.loads(r.stdout)
def listify(x): return x if isinstance(x,list) else [] if x is None else [x]
def discover():
    return ps(r'''
$c=Get-CimInstance Win32_ComputerSystem; $p=Get-CimInstance Win32_Processor | Select-Object -First 1; $o=Get-CimInstance Win32_OperatingSystem
$physical=@(Get-CimInstance Win32_DiskDrive)
$disks=@(Get-Disk | ForEach-Object {
 $d=$_; $devices=@($physical | Where-Object {$_.Index -eq $d.Number}); $pnp=if($devices.Count -eq 1){[string]$devices[0].PNPDeviceID}else{''}; $parts=@(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | ForEach-Object {
  $part=$_; $v=$null; if($part.DriveLetter){$v=Get-Volume -DriveLetter $part.DriveLetter -ErrorAction SilentlyContinue}
  [pscustomobject]@{letter=[string]$part.DriveLetter; partition=$part.PartitionNumber; size=$part.Size; total=$v.Size; free=$v.SizeRemaining; label=$v.FileSystemLabel; filesystem=$v.FileSystem}
 }); [pscustomobject]@{number=$d.Number; pnp=$pnp; model=[string]$d.FriendlyName; serial=[string]$d.SerialNumber; size=$d.Size; bus=[string]$d.BusType; health=[string]$d.HealthStatus; operational=($d.OperationalStatus -join ', '); boot=$d.IsBoot; system=$d.IsSystem; offline=$d.IsOffline; readonly=$d.IsReadOnly; parts=$parts}
}); [pscustomobject]@{pc=[pscustomobject]@{hostname=$env:COMPUTERNAME; manufacturer=$c.Manufacturer; model=$c.Model; ram=$c.TotalPhysicalMemory; cpu=$p.Name; os=$o.Caption}; disks=$disks} | ConvertTo-Json -Depth 7 -Compress
''')
def disk_for(letter):
    if not re.fullmatch('[A-Za-z]',letter): raise ValueError('Invalid drive letter.')
    return ps("Get-Partition -DriveLetter '"+letter+"' | Get-Disk | Select-Object Number,SerialNumber,FriendlyName,Size | ConvertTo-Json -Compress")
def request_safe_eject(device_id):
    """Ask Windows Plug and Play to eject this exact disk; never force removal."""
    if sys.platform!='win32':raise RuntimeError('Safe eject requires Windows.')
    import ctypes
    from ctypes import wintypes
    if not isinstance(device_id,str) or not device_id or len(device_id)>1024 or '\\x00' in device_id:
        raise ValueError('Device identity is unavailable.')
    cfg=ctypes.WinDLL('cfgmgr32')
    locate=cfg.CM_Locate_DevNodeW
    locate.argtypes=[ctypes.POINTER(wintypes.ULONG),wintypes.LPWSTR,wintypes.ULONG]
    locate.restype=wintypes.ULONG
    eject=cfg.CM_Request_Device_EjectW
    eject.argtypes=[wintypes.ULONG,ctypes.POINTER(ctypes.c_int),wintypes.LPWSTR,wintypes.ULONG,wintypes.ULONG]
    eject.restype=wintypes.ULONG
    node=wintypes.ULONG()
    code=locate(ctypes.byref(node),device_id,0)
    if code:raise RuntimeError('Windows could not locate the selected device (code %d). Refresh hardware.'%code)
    veto=ctypes.c_int();name=ctypes.create_unicode_buffer(1024)
    code=eject(node,ctypes.byref(veto),name,len(name),0)
    if code:raise RuntimeError('Windows did not approve safe removal (code %d, veto %d). Close files and retry, or use the Windows Safely Remove Hardware menu.'%(code,veto.value))
    return True

SYSTEM_ROOT_EXCLUDES={'windows','program files','program files (x86)','programdata','$recycle.bin','system volume information','recovery','perflogs','documents and settings'}
def excluded_from_pc_index(path,root,excluded):
    p=os.path.normcase(os.path.abspath(path))
    base=os.path.normcase(os.path.abspath(root))
    if any(p==x or p.startswith(x+os.sep) for x in excluded):return True
    parts=Path(os.path.relpath(p,base)).parts
    if len(parts)==1 and parts[0].casefold() in SYSTEM_ROOT_EXCLUDES|{'pagefile.sys','hiberfil.sys','swapfile.sys'}:return True
    return len(parts)>=3 and parts[0].casefold()=='users' and parts[2].casefold()=='appdata'
def scan(root,index,cancel,progress,pc_index=False,exclude_paths=()):
    excluded=tuple(os.path.normcase(os.path.abspath(x)).rstrip(os.sep) for x in exclude_paths)
    counts=dict(files=0,folders=0,empty_folders=0,photos=0,videos=0,documents=0,other=0,bytes=0,errors=0,skipped_links=0)
    sizes=dict.fromkeys(CATS.keys(),0);sizes['other']=0
    with sqlite3.connect(index) as c:
        c.execute('CREATE TABLE entries(path TEXT PRIMARY KEY,kind TEXT,size INTEGER,modified REAL,category TEXT)')
        c.execute('CREATE TABLE errors(path TEXT,message TEXT)')
        c.execute('CREATE INDEX by_category ON entries(category)')
        stack=[Path(root)];next_progress=1000
        while stack and not cancel.is_set():
            folder=stack.pop()
            try:
                with os.scandir(folder) as entries:
                    c.execute('INSERT INTO entries VALUES (?,?,?,?,?)',(str(folder),'folder',None,None,None))
                    counts['folders']+=1; had_entries=False
                    for e in entries:
                        had_entries=True
                        if cancel.is_set():break
                        if pc_index and excluded_from_pc_index(e.path,root,excluded):continue
                        try:
                            info=e.stat(follow_symlinks=False)
                            if e.is_symlink() or getattr(info,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024):
                                counts['skipped_links']+=1;continue
                            if e.is_dir(follow_symlinks=False):stack.append(Path(e.path))
                            elif e.is_file(follow_symlinks=False):
                                cat=category(e.path);counts[cat]+=1;counts['files']+=1;counts['bytes']+=info.st_size;sizes[cat]+=info.st_size
                                c.execute('INSERT INTO entries VALUES (?,?,?,?,?)',(e.path,'file',info.st_size,info.st_mtime,cat))
                        except OSError as exc:
                            counts['errors']+=1;c.execute('INSERT INTO errors VALUES (?,?)',(e.path,str(exc)))
                        if counts['files']>=next_progress: progress(dict(counts));next_progress+=1000
                    if not had_entries:counts['empty_folders']+=1
            except OSError as exc:
                counts['errors']+=1;c.execute('INSERT INTO errors VALUES (?,?)',(str(folder),str(exc)))
            if counts['folders']%100==0:c.commit()
        c.commit()
    return counts,sizes

