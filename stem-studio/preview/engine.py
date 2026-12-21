from pathlib import Path
import json, subprocess, shutil, sys, re, math
import numpy as np
import soundfile as sf
from scipy import signal

def run_hidden(*args,**kwargs):
    kwargs.setdefault('creationflags',getattr(subprocess,'CREATE_NO_WINDOW',0))
    return subprocess.run(*args,**kwargs)

AUDIO={'.wav','.mp3','.flac','.m4a','.aac','.aif','.aiff','.ogg','.opus','.wma'}

def exe(name):
    p=shutil.which(name)
    if not p: raise RuntimeError(f'{name} not found. Install FFmpeg and restart Stem Studio.')
    return p

def decode(path, rate=44100, channels=2):
    p=run_hidden([exe('ffmpeg'),'-nostdin','-v','error','-i',str(path),'-vn','-f','f32le','-ac',str(channels),'-ar',str(rate),'pipe:1'],capture_output=True)
    if p.returncode: raise RuntimeError(p.stderr.decode(errors='replace'))
    a=np.frombuffer(p.stdout,dtype='<f4').copy().reshape(-1,channels)
    if not len(a): raise ValueError('No audio samples')
    return a,rate

def export_audio(path,a,sr):
    path=Path(path)
    if path.exists(): raise FileExistsError(f'Choose a new output filename: {path.name}')
    if path.suffix.lower()=='.wav':
        sf.write(path,a,sr,subtype='FLOAT'); return
    if path.suffix.lower()=='.flac':
        sf.write(path,np.clip(a,-1,1),sr,subtype='PCM_24'); return
    if path.suffix.lower() not in ('.mp3','.m4a'): raise ValueError('Use WAV, FLAC, MP3 or M4A')
    codec=['-c:a','libmp3lame','-b:a','320k'] if path.suffix.lower()=='.mp3' else ['-c:a','aac','-b:a','256k']
    p=run_hidden([exe('ffmpeg'),'-nostdin','-v','error','-n','-f','f32le','-ar',str(sr),'-ac',str(a.shape[1]),'-i','pipe:0',*codec,str(path)],input=np.asarray(np.clip(a,-1,1),dtype='<f4').tobytes(),capture_output=True)
    if p.returncode: raise RuntimeError(p.stderr.decode(errors='replace'))

def beatmap(a,sr,progress=lambda stage:None):
    progress('Loading beat analysis engine… (first run may take longer)')
    import librosa
    progress('Preparing mono audio and resampling…')
    y=librosa.resample(a.mean(axis=1),orig_sr=sr,target_sr=22050)
    progress('Detecting transients and rhythmic onsets…')
    onset=librosa.onset.onset_strength(y=y,sr=22050)
    progress('Estimating tempo and tracking individual beats…')
    tempo,frames=librosa.beat.beat_track(onset_envelope=onset,sr=22050,trim=False)
    progress('Building waveform beat markers…')
    times=librosa.frames_to_time(frames,sr=22050)
    bpm=float(np.asarray(tempo).reshape(-1)[0])
    # The autocorrelation lag is quantized to whole analysis hops. Fit a
    # slope over the interior beats for steady tracks, excluding edge padding.
    if len(times)>=12:
        middle=times[2:-2]
        slope,intercept=np.polyfit(np.arange(len(middle)),middle,1)
        residual=middle-(slope*np.arange(len(middle))+intercept)
        if slope>0 and np.max(abs(residual))<min(.06,.15*slope):
            bpm=60/slope
    return bpm,times

def snap_cut(start,end,beats,mode,anchor=0):
    beats=np.asarray(beats)
    if end<=start: raise ValueError('End must follow start')
    if mode=='Free': return start,end
    if len(beats)<2: raise ValueError('Analyze beats first, or use Free')
    i=int(np.argmin(abs(beats-start)))
    step={'Beat':1,'Measure (4)':4,'Eight-count':8}[mode]
    if step>1:
        valid=np.arange(anchor%step,len(beats),step)
        i=int(valid[np.argmin(abs(beats[valid]-start))])
    candidates=np.arange(i+step,len(beats),step)
    if not len(candidates): raise ValueError('No complete beat-aligned cut after start')
    j=int(candidates[np.argmin(abs(beats[candidates]-end))])
    return float(beats[i]),float(beats[j])

def cut(a,sr,start,end,fade_ms=8):
    i,j=round(start*sr),round(end*sr)
    if not 0<=i<j<=len(a): raise ValueError('Cut outside song')
    out=np.concatenate((a[:i],a[j:])).copy()
    # Fade independently on either side; no overlap, no shortening beyond selection.
    n=min(round(fade_ms*sr/1000),i,len(a)-j)
    if n>0:
        ramp=np.linspace(0,1,n,dtype=np.float32)[:,None]
        out[i-n:i]*=1-ramp;out[i:i+n]*=ramp
    return out

def trim(a,sr,start,end):
    i,j=round(start*sr),round(end*sr)
    if not 0<=i<j<=len(a): raise ValueError('Trim outside song')
    return a[i:j].copy()

def tempo_change(a,sr,speed):
    if not .5<=speed<=2: raise ValueError('Speed must be 50–200%')
    p=run_hidden([exe('ffmpeg'),'-v','error','-f','f32le','-ar',str(sr),'-ac',str(a.shape[1]),'-i','pipe:0','-af',f'atempo={speed}','-f','f32le','pipe:1'],input=np.asarray(a,dtype='<f4').tobytes(),capture_output=True)
    if p.returncode: raise RuntimeError(p.stderr.decode(errors='replace'))
    return np.frombuffer(p.stdout,dtype='<f4').copy().reshape(-1,a.shape[1])

def mix(tracks,sr=44100,headroom=True):
    if not tracks: raise ValueError('Import tracks first')
    solo=any(t.get('solo') for t in tracks)
    out=np.zeros((max(len(t['audio']) for t in tracks),2),np.float32)
    for t in tracks:
        if t.get('mute') or (solo and not t.get('solo')): continue
        a=t['audio'].copy(); pan=float(t.get('pan',0)); gain=10**(float(t.get('db',0))/20)
        # Stereo balance, center unchanged.
        a[:,0]*=gain*min(1,1-pan);a[:,1]*=gain*min(1,1+pan)
        hp=float(t.get('hp',0))
        if hp>0: a=signal.sosfilt(signal.butter(2,hp,fs=sr,btype='highpass',output='sos'),a,axis=0).astype(np.float32)
        out[:len(a)]+=a
    peak=float(np.max(np.abs(out)))
    if headroom and peak>.95: out*=.95/peak
    return out,peak

def analyze(path):
    a,sr=decode(path,22050,1); y=a[:,0]; dur=len(y)/sr
    # Rank one-second windows by energy, then sample active windows throughout.
    n=sr; blocks=[y[i:i+n] for i in range(0,len(y),n)]; rms=np.array([np.sqrt(np.mean(x*x)) for x in blocks]); active=np.where(rms>max(1e-5,rms.max()*.08))[0]
    if not len(active): return {'label':'Silent','evidence':'No appreciable signal','duration':dur,'peak':0.,'clip':0,'samples':[]}
    pick=active[np.unique(np.linspace(0,len(active)-1,min(12,len(active))).astype(int))]; sample=np.concatenate([blocks[i] for i in pick]); f,p=signal.welch(sample,fs=sr,nperseg=min(2048,len(sample))); total=max(float(p.sum()),1e-20)
    low=float(p[f<150].sum()/total); high=float(p[f>4000].sum()/total); crest=float(np.max(abs(sample))/max(np.sqrt(np.mean(sample**2)),1e-9));
    if low>.65 and crest>5: label='Kick / low percussion'
    elif low>.60: label='Bass / low instrument'
    elif high>.30 and crest>4: label='Hi-hat / cymbals'
    elif crest>5: label='Snare / percussion'
    else: label='Unknown — review'
    return {'label':label,'duration':dur,'peak':float(np.max(abs(y))),'clip':int(np.sum(abs(y)>=.999)),'evidence':f'Low band {low:.0%}; high band {high:.0%}; crest {crest:.1f}; {len(pick)} active samples. Heuristic, not AI confidence.','samples':sample}

def ai_labels(sample):
    # Optional AudioSet model, general audio tagging, not a dedicated studio classifier.
    from transformers import pipeline
    global _classifier
    if '_classifier' not in globals(): _classifier=pipeline('audio-classification',model='MIT/ast-finetuned-audioset-10-10-0.4593',device=-1)
    x=signal.resample_poly(sample,320,441).astype(np.float32)
    return _classifier({'array':x,'sampling_rate':16000},top_k=5)

def safe_name(s): return re.sub(r'[^\w .-]+','_',s).strip(' .')[:90] or 'Track'

def aligned_export(tracks,folder,sr=44100):
    folder=Path(folder); folder.mkdir(parents=True,exist_ok=False); length=max(len(t['audio']) for t in tracks)
    for i,t in enumerate(tracks,1):
        a=t['audio']; padded=np.pad(a,((0,length-len(a)),(0,0)))
        export_audio(folder/f'{i:02d} - {safe_name(t["name"])}.wav',padded,sr)
    (folder/'README.txt').write_text('Raw decoded tracks, common start 0:00, padded to same end; 44.1 kHz stereo 32-bit float WAV. Import all at the same start in Studio One. Mixer effects not baked. Original offsets not inferred.\n',encoding='utf8')

# Offline mixing engine. Signal flow: trim -> HP/EQ -> gate -> compressor -> fader/pan -> bus.
def defaults():
    return dict(input_db=0, hp=0, low=0, mid=0, high=0, mid_hz=1000, gate=False, gate_db=-50, gate_attack=5, gate_hold=40, gate_release=100, comp=False, threshold=-18, ratio=3, attack=15, release=120, makeup=0, db=0, pan=0, mute=False, solo=False, bus='Direct')

def peaking(a,sr,hz,db,q=.8):
    if not db: return a
    A=10**(db/40); w=2*np.pi*min(hz,sr*.45)/sr; alpha=np.sin(w)/(2*q); c=np.cos(w)
    return signal.lfilter([1+alpha*A,-2*c,1-alpha*A],[1+alpha/A,-2*c,1-alpha/A],a,axis=0).astype(np.float32)

def dynamics(a,sr,settings,gate=False):
    n=max(1,round(sr*.005)); count=(len(a)+n-1)//n
    peaks=np.max(np.abs(np.pad(a,((0,count*n-len(a)),(0,0))).reshape(count,n,-1)),axis=(1,2)); db=20*np.log10(np.maximum(peaks,1e-9))
    if gate:
        target=np.where(db>=settings['gate_db'],0.,-70.); attack=settings['gate_attack']; release=settings['gate_release']; hold=round(settings['gate_hold']/5); last=0
        for i in range(count):
            if target[i]==0: last=hold
            elif last>0: target[i]=0; last-=1
    else:
        target=-np.maximum(db-settings['threshold'],0)*(1-1/max(1,settings['ratio'])); attack=settings['attack']; release=settings['release']
    env=np.empty(count); g=0.
    for i,t in enumerate(target):
        faster=(t>g) if gate else (t<g); coeff=np.exp(-5/max(0.01,attack if faster else release)); g=coeff*g+(1-coeff)*t; env[i]=g
    gain=np.interp(np.arange(len(a)),np.arange(count)*n,env)
    if not gate: gain+=settings['makeup']
    return (a*10**(gain[:,None]/20)).astype(np.float32)

def channel(a,sr,s):
    s={**defaults(),**s}; a=a.copy()*10**(s['input_db']/20)
    if s['hp']>0: a=signal.sosfilt(signal.butter(2,min(s['hp'],sr*.45),fs=sr,btype='highpass',output='sos'),a,axis=0).astype(np.float32)
    for hz,db in [(120,s['low']),(s['mid_hz'],s['mid']),(8000,s['high'])]: a=peaking(a,sr,hz,db)
    if s['gate']: a=dynamics(a,sr,s,True)
    if s['comp']: a=dynamics(a,sr,s)
    a*=10**(s['db']/20); pan=s['pan']; a[:,0]*=min(1,1-pan); a[:,1]*=min(1,1+pan)
    return a

def peak_db(a): return 20*np.log10(max(1e-9,float(np.max(abs(a)))))

def render_mix(tracks,sr,buses=None,master=None,ceiling=-1):
    if not tracks: raise ValueError('Import tracks first')
    buses=buses or {}; master=master or {}; solo=any(t.get('solo') for t in tracks); length=max(len(t['audio']) for t in tracks); groups={}; meters={}
    for i,t in enumerate(tracks):
        if t.get('mute') or (solo and not t.get('solo')): continue
        a=channel(t['audio'],sr,t); meters[i]=peak_db(a); name=t.get('bus','Direct')
        if name not in groups: groups[name]=np.zeros((length,2),np.float32)
        groups[name][:len(a)]+=a
    out=np.zeros((length,2),np.float32)
    for name,a in groups.items():
        s=buses.get(name,{})
        if not s.get('mute'): out+=channel(a,sr,s)
    out=channel(out,sr,master); before=peak_db(out)
    # Safety ceiling via whole-render gain reduction (not a brickwall limiter).
    if ceiling is not None and before>ceiling: out*=10**((ceiling-before)/20)
    return out,meters,before,peak_db(out)

RESTORE_PRESETS={
 'Raw / Original':dict(hum=False,hum_hz=60,hum_amount=0,hiss=False,hiss_db=0,wet=100),
 'Natural':dict(hum=True,hum_hz=60,hum_amount=35,hiss=False,hiss_db=6,wet=50),
 'Vintage tape':dict(hum=True,hum_hz=60,hum_amount=55,hiss=True,hiss_db=6,wet=65),
 'Hum only':dict(hum=True,hum_hz=60,hum_amount=100,hiss=False,hiss_db=0,wet=100),
}

def restore(a,sr,s):
    if s.get('bypass'):return a.copy()
    out=a.copy()
    if s.get('hum'):
        cleaned=out.copy()
        for h in range(1,5):
            b,c=signal.iirnotch(s['hum_hz']*h,35,fs=sr)
            cleaned=signal.filtfilt(b,c,cleaned,axis=0).astype(np.float32) if len(cleaned)>12 else cleaned
        amount=s['hum_amount']/100;out=out*(1-amount)+cleaned*amount
    if s.get('hiss') and s['hiss_db']>0:
        # afftdn uses 25 ms analysis hop; compensate known 44.1 kHz delay.
        delay=int(sr*.025); padded=np.pad(out,((0,delay),(0,0)))
        p=run_hidden([exe('ffmpeg'),'-v','error','-f','f32le','-ar',str(sr),'-ac',str(a.shape[1]),'-i','pipe:0','-af',f"afftdn=nr={max(.01,s['hiss_db'])}:nf=-45",'-f','f32le','pipe:1'],input=np.asarray(padded,dtype='<f4').tobytes(),capture_output=True)
        if p.returncode:raise RuntimeError(p.stderr.decode(errors='replace'))
        out=np.frombuffer(p.stdout,dtype='<f4').copy().reshape(-1,a.shape[1]);out=out[delay:];out=np.pad(out,((0,max(0,len(a)-len(out))),(0,0)))[:len(a)]
    wet=s['wet']/100
    return (a*(1-wet)+out*wet).astype(np.float32)

def guess_bus(label):
    s=label.lower()
    if any(x in s for x in ('drum','kick','snare','tom','cymbal','hi-hat','overhead')):return 'Drums'
    if any(x in s for x in ('vocal','voice','singing')) and 'no_vocal' not in s:return 'Vocals'
    if any(x in s for x in ('bass','guitar','piano','keys','other')):return 'Instruments'
    return 'Direct'


"""Non-destructive tempo stage for the Dance Editor."""
from dataclasses import dataclass
import math

@dataclass(frozen=True)
class TempoEdit:
    base: object
    audio: object
    rate: float = 1.0

    @classmethod
    def original(cls, audio):
        return cls(audio, audio)

    def with_rate(self, sr, rate):
        if not math.isfinite(rate) or not .5 <= rate <= 2:
            raise ValueError('Tempo must be 50–200%')
        if rate == self.rate:
            return self
        audio = self.base if rate == 1 else tempo_change(self.base, sr, rate)
        if not len(audio):
            raise ValueError('Tempo result is empty')
        return TempoEdit(self.base, audio, rate)

    def with_cut(self, sr, start, end, fade_ms=8, keep=False):
        # The displayed timeline is stretched; keep edits on the native-rate
        # version. Duration mapping is approximate for time-stretched transients.
        i,j=round(start*sr),round(end*sr)
        if not 0 <= i < j <= len(self.audio):
            raise ValueError('Selection outside song')
        scale=len(self.base)/len(self.audio)
        a,b=round(i*scale)/sr,round(j*scale)/sr
        base=trim(self.base,sr,a,b) if keep else cut(self.base,sr,a,b,fade_ms*scale)
        if not len(base):
            raise ValueError('Edit would remove the entire song')
        return TempoEdit.original(base).with_rate(sr,self.rate)
