"""Opt-in downloader runtime, isolated from Stem Studio's audio/AI dependencies."""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
import json, os, queue, re, shutil, subprocess, sys, tempfile, threading, hashlib, urllib.request, zipfile
import mastering as M

FORMATS=("mp3","wav","flac","m4a")
BITRATES=("128","192","256","320")

@dataclass(frozen=True)
class Request:
    urls: tuple
    directory: Path
    format: str="mp3"
    bitrate: str="320"
    playlist: bool=False
    start: float|None=None
    end: float|None=None

    def validate(self):
        if not self.urls or len(self.urls)>100:
            raise ValueError("Enter 1–100 web URLs, one per line.")
        for url in self.urls:
            p=urlsplit(url)
            if p.scheme not in ("http","https") or not p.hostname or p.username or p.password or any(c.isspace() for c in url):
                raise ValueError("Use complete HTTP or HTTPS links.")
        if self.format not in FORMATS or self.bitrate not in BITRATES:
            raise ValueError("Invalid audio format or MP3 bitrate.")
        if self.start is not None and (self.end is None or not 0<=self.start<self.end<=86400):
            raise ValueError("Enter a valid start and end time.")
        if (self.start is None)!=(self.end is None):raise ValueError("Enter both start and end.")
        if self.start is not None and self.playlist:raise ValueError("Time-range downloads require single-video mode.")
        return self


def python_exe():
    p=Path(sys.executable)
    if p.name.lower()=="pythonw.exe" and p.with_name("python.exe").exists():p=p.with_name("python.exe")
    return str(p)


def execute(args,cancel,emit):
    """Stream logs and cancel the complete downloader/FFmpeg process tree on Windows."""
    if cancel.is_set():raise InterruptedError("Cancelled")
    flags=getattr(subprocess,"CREATE_NO_WINDOW",0)
    proc=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
        encoding="utf-8",errors="replace",bufsize=1,creationflags=flags,
        start_new_session=os.name!="nt",env={**os.environ,"PYTHONIOENCODING":"utf-8"})
    lines=queue.Queue(maxsize=256)
    def reader():
        try:
            for line in proc.stdout:
                while not cancel.is_set():
                    try:lines.put(line.rstrip(),timeout=.1);break
                    except queue.Full:pass
        finally:
            if not cancel.is_set():lines.put(None)
    thread=threading.Thread(target=reader,daemon=True);thread.start()
    try:
        while True:
            if cancel.is_set():raise InterruptedError("Cancelled")
            try:line=lines.get(timeout=.1)
            except queue.Empty:continue
            if line is None:break
            emit(line)
        code=proc.wait()
        if code:raise RuntimeError(f"Downloader exited with code {code}. See the activity log; update the downloader engine if needed.")
    finally:
        if proc.poll() is None:
            if os.name=="nt":
                subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
            else:
                import signal
                try:os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        thread.join(timeout=2)
        proc.stdout.close()


class Downloader:
    def __init__(self,folder):
        self.folder=Path(folder);self.runtime=self.folder/"runtime"

    def installed(self):
        return (self.runtime/"yt_dlp"/"__main__.py").is_file()

    def command(self):
        if not self.installed():raise RuntimeError("Install the downloader engine first.")
        return [python_exe(),"-u","-c","import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('yt_dlp',run_name='__main__')",str(self.runtime)]

    def js_path(self):
        local=self.folder/"deno.exe"
        return str(local) if local.is_file() else shutil.which("deno")

    def setup_js(self,cancel,emit):
        if self.js_path() or shutil.which("node") or os.name!="nt":return
        emit("Installing Deno JavaScript runtime from its official GitHub release…")
        with urllib.request.urlopen(urllib.request.Request("https://api.github.com/repos/denoland/deno/releases/latest",headers={"User-Agent":"StemStudio"}),timeout=45) as reply:
            assets=json.load(reply)["assets"]
        asset=next(a for a in assets if a["name"]=="deno-x86_64-pc-windows-msvc.zip")
        digest=asset.get("digest") or ""
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):raise RuntimeError("Deno release has no verifiable checksum; install Deno separately.")
        url=asset["browser_download_url"]
        if not url.startswith("https://github.com/denoland/deno/releases/download/"):raise RuntimeError("Unexpected Deno download URL")
        with tempfile.TemporaryDirectory(prefix="deno-",dir=self.folder) as temp:
            z=Path(temp)/"deno.zip";h=hashlib.sha256();size=0
            with urllib.request.urlopen(url,timeout=60) as source,z.open("wb") as dest:
                while True:
                    if cancel.is_set():raise InterruptedError("Cancelled")
                    chunk=source.read(1024*1024)
                    if not chunk:break
                    size+=len(chunk)
                    if size>200*1024*1024:raise RuntimeError("Unexpected Deno archive size")
                    h.update(chunk);dest.write(chunk)
            if "sha256:"+h.hexdigest()!=digest:raise RuntimeError("Deno checksum mismatch")
            with zipfile.ZipFile(z) as archive:
                info=archive.getinfo("deno.exe")
                if info.file_size>250*1024*1024:raise RuntimeError("Unexpected executable size")
                local=Path(temp)/"deno.exe"
                with archive.open(info) as src,local.open("wb") as dest:shutil.copyfileobj(src,dest)
            execute([str(local),"--version"],cancel,emit)
            local.replace(self.folder/"deno.exe")

    def setup(self,cancel,emit):
        self.folder.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="engine-",dir=self.folder) as tmp:
            target=Path(tmp)/"runtime"
            execute([python_exe(),"-m","pip","--disable-pip-version-check","install","--upgrade","--target",str(target),"--index-url","https://pypi.org/simple","yt-dlp[default]"],cancel,emit)
            if not (target/"yt_dlp"/"__main__.py").is_file():raise RuntimeError("Downloader installation incomplete.")
            execute([python_exe(),"-c","import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('yt_dlp',run_name='__main__')",str(target),"--version"],cancel,emit)
            old=Path(tmp)/"previous"
            if self.runtime.exists():self.runtime.rename(old)
            try:target.rename(self.runtime)
            except Exception:
                if old.exists():old.rename(self.runtime)
                raise
        try:self.setup_js(cancel,emit)
        except InterruptedError:raise
        except Exception as e:emit(f"JavaScript runtime setup did not complete: {e}. Install Deno from deno.com if YouTube requests it.")

    def base(self):
        args=self.command()+["--ignore-config","--no-cache-dir","--no-colors","--socket-timeout","30","--ffmpeg-location",str(Path(M.exe("ffmpeg")).parent)]
        if self.js_path():args += ["--js-runtimes","deno:"+self.js_path()]
        elif shutil.which("node"):args += ["--js-runtimes","node"]
        return args

    def options(self,r):
        r.validate()
        args=self.base()+["--newline","--no-overwrites","--windows-filenames","--no-mtime","--no-simulate",
              "--yes-playlist" if r.playlist else "--no-playlist",
              "--extract-audio","--format","bestaudio/best","--audio-format",r.format,
              "--paths",str(r.directory.resolve()),"--output",("%(title).140B [%(id)s] %(section_start)s-%(section_end)s.%(ext)s" if r.start is not None else "%(title).150B [%(id)s].%(ext)s"),
              "--embed-metadata","--print","after_move:STEM_FILE:%(filepath)j","--progress"]
        if r.format=="mp3":args += ["--audio-quality",r.bitrate+"K"]
        if r.format in ("mp3","m4a","flac"):args += ["--embed-thumbnail"]
        if r.start is not None:
            args += ["--download-sections",f"*{r.start:g}-{r.end:g}"]
        return args

    def inspect(self,r,cancel,emit):
        r.validate();raw=[]
        def line(x):
            if x.startswith("{"):raw.append(json.loads(x))
            else:emit(x)
        execute(self.base()+["--skip-download","--dump-single-json","--flat-playlist" if r.playlist else "--no-playlist","--",r.urls[0]],cancel,line)
        if not raw:raise RuntimeError("No media metadata returned.")
        return raw[0]

    def download(self,r,cancel,emit,complete):
        r.validate();r.directory.mkdir(parents=True,exist_ok=True)
        base=self.options(r)
        failed=[]
        for i,url in enumerate(r.urls,1):
            if cancel.is_set():break
            emit(f"[{i}/{len(r.urls)}] {url}")
            def line(x):
                if x.startswith("STEM_FILE:"):
                    p=Path(json.loads(x[len("STEM_FILE:"):])).resolve()
                    if p.is_file() and p.is_relative_to(r.directory.resolve()) and p.suffix.lower()=="."+r.format:complete(p)
                else:emit(x)
            try:execute(base+["--",url],cancel,line)
            except InterruptedError:break
            except Exception as e:failed.append(url);emit(str(e))
        return failed
