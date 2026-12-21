"""Bounded, seekable FFmpeg playback using a producer and a PortAudio callback."""
import queue
import subprocess
import threading
import numpy as np
import mastering as M

class Player:
    rate=44100
    block=2048

    def __init__(self):
        self.stream=None;self.proc=None;self.thread=None;self.cancel=None
        self.playing=False;self.position=0.;self.error="";self.ended=False
        self.peak=-180.

    def stop(self):
        self.playing=False;self.ended=False
        if self.cancel:self.cancel.set()
        if self.stream:
            try:self.stream.abort();self.stream.close()
            finally:self.stream=None
        if self.proc:
            if self.proc.poll() is None:self.proc.kill()
        if self.thread:self.thread.join(2)
        self.proc=self.thread=self.cancel=None

    def play(self,path,start,end,device=None,gain=1.):
        import sounddevice as sd
        self.stop()
        self.position=start;self.ended=False;self.error=""
        if end<=start:return
        q=queue.Queue(16);cancel=threading.Event();self.cancel=cancel
        proc=subprocess.Popen([M.exe("ffmpeg"),"-nostdin","-v","error","-ss",str(start),"-i",str(path),"-map","0:a:0","-t",str(end-start),"-ac","2","-ar",str(self.rate),"-f","f32le","pipe:1"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.proc=proc
        def put(x):
            while not cancel.is_set():
                try:q.put(x,timeout=.1);return
                except queue.Full:pass
        def read():
            try:
                while not cancel.is_set():
                    data=proc.stdout.read(self.block*8)
                    if not data:break
                    put(np.frombuffer(data,dtype="<f4").reshape(-1,2))
                code=proc.wait()
                if code and not cancel.is_set():self.error=f"Audio decoder failed ({code})"
            except Exception as e:
                if not cancel.is_set():self.error=str(e)
            finally:
                proc.stdout.close()
                put(None)
        self.thread=threading.Thread(target=read,daemon=True);self.thread.start()
        pending=np.empty((0,2),np.float32);frames=0
        def callback(out,n,t,status):
            nonlocal pending,frames
            out.fill(0);i=0
            while i<n:
                if not len(pending):
                    try:pending=q.get_nowait()
                    except queue.Empty:break
                    if pending is None:
                        self.position=min(end,start+frames/self.rate)
                        self.ended=True;self.playing=False
                        raise sd.CallbackStop
                count=min(n-i,len(pending))
                out[i:i+count]=np.clip(pending[:count]*gain,-1,1)
                pending=pending[count:];i+=count;frames+=count
            self.position=min(end,start+frames/self.rate)
            self.peak=20*np.log10(max(1e-9,float(np.max(np.abs(out)))))
        try:
            self.stream=sd.OutputStream(samplerate=self.rate,channels=2,dtype="float32",device=device,blocksize=self.block,callback=callback)
            self.playing=True;self.stream.start()
        except Exception:
            self.stop();raise
