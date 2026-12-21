"""Local, disk-backed stereo/mono mastering. No AI or whole-track RAM buffers."""
from dataclasses import dataclass, field, replace
from pathlib import Path
import json
import math
import re
import shutil
import subprocess
import tempfile
import numpy as np

FILTER_TYPES = ("Bell","Low shelf","High shelf","High pass","Low pass","Notch")
BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
FORMATS = (".wav", ".mp3", ".flac", ".m4a", ".aac", ".aif", ".aiff", ".ogg", ".opus", ".wma")
OUTPUTS = {".wav": ["-c:a", "pcm_s24le", "-rf64", "auto"],
           ".flac": ["-c:a", "flac", "-sample_fmt", "s32"],
           ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
           ".m4a": ["-c:a", "aac", "-b:a", "256k"]}

@dataclass(frozen=True)
class Settings:
    mode: str = "Loudness"
    target: float = -9
    ceiling: float = -1
    gain: float = 0
    limiter: bool = True
    eq: tuple = (0,) * 10
    parametric: tuple = ((40,0,.7),(100,0,.7),(250,0,1),(600,0,1),(1500,0,1),(3500,0,1),(8000,0,.7),(15000,0,.7))
    filter_types: tuple = ("Bell",)*8
    eq_enabled: bool = True
    bass: float = 0
    compressor: bool = False
    threshold: float = -18
    ratio: float = 2
    attack: float = 20
    release: float = 150
    knee: float = 3
    makeup: float = 0
    auto_makeup: bool = False
    width: float = 100
    balance: float = 0
    hum: int = 0
    noise: float = 0
    declip: bool = False
    trim: bool = False
    fade_in: float = 0
    fade_out: float = 0

PRESETS = {
    "Volume Only": Settings(),
    "CD Master": Settings(limiter=True),
    "Dance Performance": Settings(limiter=True, target=-9, bass=1.5),
    "Live Recording": Settings(target=-12, limiter=True, compressor=True, ratio=1.5),
    "Bass Boost": Settings(bass=4),
    "Vocal Clarity": Settings(eq=(0,0,-1,-2,-1,0,2,2,0,0)),
    "Clean Recording": Settings(hum=60, noise=6, target=-12),
}

@dataclass(frozen=True)
class Stats:
    lufs: float
    true_peak: float
    peak: float
    rms: float
    lra: float

    @property
    def crest(self):
        return self.peak-self.rms if math.isfinite(self.rms) else float("nan")

@dataclass(frozen=True)
class Info:
    duration: float
    rate: int
    channels: int

@dataclass(frozen=True)
class Result:
    before: Stats
    after: Stats
    gain: float
    note: str
    duration: float
    path: Path
    start: float = 0

def exe(name):
    # The installed launcher puts private FFmpeg on PATH; also find it directly.
    candidate = Path(__file__).resolve().parent.parent / "ffmpeg" / "bin" / (name + ".exe")
    p = str(candidate) if candidate.is_file() else shutil.which(name)
    if not p:
        raise RuntimeError(f"{name} was not found in the Stem Studio runtime.")
    return p

def run(args, *, binary="ffmpeg"):
    p = subprocess.run([exe(binary), *map(str,args)], capture_output=True,
                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if p.returncode:
        raise RuntimeError(p.stderr.decode(errors="replace")[-2200:] or f"{binary} failed")
    return p

def probe(path):
    p = run(["-v","error","-select_streams","a:0","-show_entries",
             "stream=sample_rate,channels,duration:format=duration","-of","json",path], binary="ffprobe")
    data=json.loads(p.stdout)
    if not data.get("streams"):
        raise ValueError("No audio stream in file.")
    stream=data["streams"][0]
    duration=float(stream.get("duration") if stream.get("duration") not in (None,"N/A") else data.get("format",{}).get("duration",0))
    info=Info(duration,int(stream["sample_rate"]),int(stream["channels"]))
    if info.channels not in (1,2) or not math.isfinite(duration) or duration<=0:
        raise ValueError("Choose a valid mono or stereo recording.")
    return info

def analyze(path):
    p=run(["-hide_banner","-nostdin","-nostats","-v","info","-i",path,"-map","0:a:0",
           "-af","ebur128=peak=true:framelog=verbose,astats=measure_perchannel=none:measure_overall=Peak_level+RMS_level",
           "-f","null","-"])
    log=p.stderr.decode(errors="replace")
    def read(pattern):
        vals=re.findall(pattern+r"\s*([-+]?(?:\d+(?:\.\d+)?|inf|nan))",log,re.I)
        if not vals:
            raise RuntimeError("FFmpeg could not measure loudness.")
        return float(vals[-1])
    stats=Stats(read(r"\bI:"),read(r"\bPeak:"),read(r"Peak level dB:"),read(r"RMS level dB:"),read(r"\bLRA:"))
    if not math.isfinite(stats.rms) or stats.lufs <= -70:
        stats=replace(stats,lufs=float("-inf"))
    return stats

def db(x):
    return 10**(x/20)

def validate(s):
    def bounded(x,lo,hi):
        if not math.isfinite(x) or not lo<=x<=hi:
            raise ValueError(f"Setting {x} outside range {lo} to {hi}.")
    if s.mode not in ("Loudness","Peak","Manual"):
        raise ValueError("Unknown gain mode")
    for x,lo,hi in [(s.target,-30,-5),(s.ceiling,-6,-.1),(s.gain,-60,60),
                    (s.bass,-12,12),(s.threshold,-60,0),(s.ratio,1,10),
                    (s.knee,0,18),(s.makeup,0,24),(s.attack,1,200),(s.release,10,2000),(s.width,0,200),
                    (s.balance,-100,100),(s.noise,0,24),(s.fade_in,0,30),(s.fade_out,0,30)]:
        bounded(x,lo,hi)
    if len(s.eq)!=10 or len(s.parametric) not in (3,8) or s.hum not in (0,50,60):
        raise ValueError("Invalid EQ or hum settings")
    for gain in s.eq: bounded(gain,-12,12)
    if len(s.filter_types)!=8 or any(t not in FILTER_TYPES for t in s.filter_types):raise ValueError("Invalid filter type")
    for f,g,q in s.parametric:
        bounded(f,20,20000); bounded(g,-12,12); bounded(q,.2,12)

def silence_bounds(path, duration):
    p=run(["-hide_banner","-nostdin","-nostats","-i",path,"-map","0:a:0",
           "-af","silencedetect=noise=-55dB:d=0.25","-f","null","-"])
    log=p.stderr.decode(errors="replace")
    start=0.; end=duration
    events=re.findall(r"silence_(start|end):\s*([\d.]+)",log)
    if events and events[0][0]=="start" and float(events[0][1])<=.02:
        if len(events)<2 or float(events[1][1])>=duration-.02:
            raise ValueError("Recording contains only silence at the trim threshold.")
        start=max(0,float(events[1][1])-.05)
    if events and events[-1][0]=="end" and float(events[-1][1])>=duration-.05 and len(events)>=2:
        end=min(duration,float(events[-2][1])+.05)
    elif events and events[-1][0]=="start":
        end=min(duration,float(events[-1][1])+.05)
    if end<=start: raise ValueError("Trim would remove the recording.")
    return start,end

def compressor_makeup(s):
    return min(24,max(0,-s.threshold*(1-1/s.ratio)/2)) if s.auto_makeup else s.makeup

def effects(s,info,start,end):
    f=[]
    if s.trim: f += [f"atrim=start={start}:end={end}", "asetpts=PTS-STARTPTS"]
    if s.declip: f += ["adeclip"]
    if s.hum:
        f += [f"equalizer=f={s.hum*h}:t=q:w=30:g=-18" for h in range(1,5) if s.hum*h<info.rate/2]
    if s.noise: f += [f"afftdn=nr={s.noise}:nf=-45"]
    if s.bass: f += [f"bass=f=100:g={s.bass}"]
    if s.eq_enabled:
        for freq,g in zip(BANDS,s.eq):
            if g and freq<info.rate*.48:f += [f"equalizer=f={freq}:t=q:w=1.4:g={g}"]
        for (freq,g,q),kind in zip(s.parametric,s.filter_types):
            if freq>=info.rate*.48:continue
            if kind in ("Bell","Low shelf","High shelf"):
                if g:f += [f"{ {'Bell':'equalizer','Low shelf':'bass','High shelf':'treble'}[kind]}=f={freq}:t=q:w={q}:g={g}"]
            else:f += [f"{ {'High pass':'highpass','Low pass':'lowpass','Notch':'bandreject'}[kind]}=f={freq}:t=q:w={q}"]
    if s.compressor:
        makeup=compressor_makeup(s)
        f += [f"acompressor=threshold={db(s.threshold)}:ratio={s.ratio}:attack={s.attack}:release={s.release}:knee={max(1,db(s.knee))}:makeup={db(makeup)}:link=maximum: detection=peak".replace(": ",":")]
    if info.channels==2 and (s.width!=100 or s.balance):
        f += [f"stereotools=base={(s.width-100)/100}:balance_out={s.balance/100}"]
    length=end-start
    if s.fade_in: f += [f"afade=t=in:st=0:d={min(length,s.fade_in)}"]
    if s.fade_out:
        d=min(length,s.fade_out); f += [f"afade=t=out:st={length-d}:d={d}"]
    return f

def render(path,dest,filters,codec=None):
    args=["-hide_banner","-nostdin","-v","error","-y","-i",path,"-map","0:a:0","-vn","-sn","-dn"]
    if filters: args += ["-af",",".join(filters)]
    run([*args,*(codec or ["-c:a","pcm_f32le","-rf64","auto"]),dest])

def master(path,folder,s,original=None):
    """Create a verified floating-point master in the caller's temporary folder."""
    validate(s)
    path=Path(path); folder=Path(folder)
    info=probe(path); before=original if original is not None else analyze(path)
    start,end=silence_bounds(path,info.duration) if s.trim else (0., info.duration)
    prep=effects(s,info,start,end)
    source=path; stats=before
    if prep:
        source=folder/"effects.wav"
        render(path,source,prep); stats=analyze(source)
    cap=s.ceiling-.15  # margin for true-peak meter resolution and PCM conversion
    if s.mode=="Loudness":
        requested=s.target-stats.lufs if math.isfinite(stats.lufs) else 0
    elif s.mode=="Peak":
        requested=cap-stats.true_peak if math.isfinite(stats.true_peak) else 0
    else: requested=s.gain
    requested=max(-120,min(60,requested))
    safe=cap-stats.true_peak if math.isfinite(stats.true_peak) else requested
    applied=requested if s.limiter else min(requested,safe)
    # Only active when necessary. Oversampled limiter, followed by independent true-peak verification.
    limited=s.limiter and requested>safe
    dst=folder/"master.wav"
    # With limiter on, compensate for energy removed by the limiter. Bounded
    # to avoid crushing very dynamic material in pursuit of a numeric target.
    limit_cap=cap
    maximum_gain=min(60,requested+6)
    for attempt in range(4):
        filters=[] if abs(applied)<1e-9 else [f"volume={applied}dB:precision=double"]
        if limited:
            high=max(info.rate,min(192000,info.rate*4))
            filters += [f"aresample={high}",f"alimiter=limit={db(limit_cap)}:attack=5:release=100:level=0:latency=1",f"aresample={info.rate}"]
        render(source,dst,filters)
        after=analyze(dst)
        if limited and attempt<3:
            if after.true_peak>s.ceiling:
                limit_cap=max(-23.9,limit_cap-(after.true_peak-cap))
                continue
            if s.mode=="Loudness" and math.isfinite(after.lufs) and after.lufs<s.target-.3 and applied<maximum_gain-.1:
                applied=min(maximum_gain,applied+s.target-after.lufs)
                continue
        break
    if after.true_peak>s.ceiling:
        # Final small safety margin when resampling or measurement rounds up.
        fixed=folder/"safe.wav"
        correction=cap-after.true_peak
        render(dst,fixed,[f"volume={correction}dB"])
        dst=fixed; after=analyze(dst)
    if after.true_peak>s.ceiling:
        raise RuntimeError("True peak safety verification failed.")
    if s.mode=="Loudness" and not math.isfinite(stats.lufs):
        note="Loudness below the measurement gate; automatic loudness boost skipped. Try Peak or Manual."
    elif s.mode=="Loudness" and after.lufs<s.target-.3:
        note=f"Target not reached ({s.target:g} LUFS). " + ("Limiter/peak ceiling constrained output." if s.limiter else "Peak ceiling protected dynamics; enable limiter if desired.")
    else: note="Target processed."
    if limited: note+=" Limiter active; transients may change."
    if prep: note+=" Optional effects applied."
    return Result(before,after,applied,note,probe(dst).duration,dst,start)

def save(result,destination,ceiling):
    """Encode and remeasure the actual output, never replace an existing file."""
    out=Path(destination)
    if out.suffix.lower() not in OUTPUTS: raise ValueError("Use WAV, FLAC, MP3 or M4A.")
    if out.exists(): raise FileExistsError(out)
    with tempfile.TemporaryDirectory(prefix=".stem-master-",dir=out.parent) as tmp:
        stage=Path(tmp)/out.name
        gain=0.
        for _ in range(4):
            render(result.path,stage,[f"volume={gain}dB"] if gain else [],OUTPUTS[out.suffix.lower()])
            actual=analyze(stage)
            if actual.true_peak<=ceiling: break
            gain+=ceiling-.25-actual.true_peak
        else: raise RuntimeError("Encoded true peak exceeded ceiling; no output saved.")
        created=False
        try:
            with out.open("xb") as target:
                created=True
                with stage.open("rb") as src: shutil.copyfileobj(src,target,1024*1024)
        except Exception:
            if created: out.unlink(missing_ok=True)
            raise
        return actual

def excerpt(path,start=0,duration=30):
    """Bounded playback buffer; existing Studio monitor uses 44.1 kHz stereo."""
    p=run(["-nostdin","-v","error","-ss",max(0,start),"-i",path,"-map","0:a:0",
           "-t",duration,"-ac","2","-ar","44100","-f","f32le","pipe:1"])
    a=np.frombuffer(p.stdout,dtype="<f4").copy().reshape(-1,2)
    if not len(a): raise ValueError("No audio at selected start.")
    return a

def spectrum(audio):
    n=min(8192,len(audio))
    if n<2: return np.zeros(64)
    # Average energy, not mono cancellation, across a few representative windows.
    p=np.zeros(n//2+1)
    for i in np.linspace(0,len(audio)-n,min(24,max(1,len(audio)//n))).astype(int):
        chunk=audio[i:i+n]*np.hanning(n)[:,None]
        p+=np.mean(abs(np.fft.rfft(chunk,axis=0))**2,axis=1)
    freq=np.fft.rfftfreq(n,1/44100)
    edges=np.geomspace(25,20000,65)
    vals=np.array([np.max(p[(freq>=lo)&(freq<hi)],initial=0) for lo,hi in zip(edges,edges[1:])])
    return np.maximum(-75,10*np.log10(np.maximum(vals,1e-20)/max(1e-20,vals.max())))

def next_name(folder,stem,ext):
    folder=Path(folder); base=folder/(stem+" - Master"+ext)
    i=2
    while base.exists():
        base=folder/(f"{stem} - Master ({i})"+ext); i+=1
    return base


def envelope(path, info, bins=16000):
    """Bounded waveform scan; FFmpeg emits one peak per block, not decoded audio."""
    step=max(1,math.ceil(info.duration*info.rate/bins))
    p=run(["-hide_banner","-nostdin","-v","info","-i",path,"-map","0:a:0",
        "-af",f"asetnsamples=n={step}:p=0,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,ametadata=mode=print:key=lavfi.astats.Overall.Peak_level",
        "-f","null","-"])
    values=re.findall(r"lavfi\.astats\.Overall\.Peak_level=([-+]?inf|[-+\d.e]+)",p.stderr.decode(errors="replace"))
    return np.asarray([min(1.,db(float(v))) for v in values],dtype=np.float32),step*44100/info.rate


def quick_preview(path, folder, s, original, start, duration, info=None):
    """Render only the requested region, estimating gain from the full original.
    No independent loudness normalization of a quiet/loud excerpt.
    """
    validate(s)
    info=info or probe(path)
    start=max(0,min(float(start),info.duration-.001))
    duration=min(max(.001,float(duration)),info.duration-start,300.)
    folder=Path(folder); dst=folder/"preview.wav"
    warm=min(start,1.)
    # Whole-track trims/fades are intentionally excluded from short audition.
    approximate=replace(s,trim=False,fade_in=0,fade_out=0)
    filters=effects(approximate,info,0,duration+warm)
    cap=s.ceiling-.15
    gain=(s.target-original.lufs if math.isfinite(original.lufs) else 0) if s.mode=="Loudness" else (cap-original.true_peak if math.isfinite(original.true_peak) else 0) if s.mode=="Peak" else s.gain
    gain=max(-120,min(60,gain))
    if not s.limiter and math.isfinite(original.true_peak):
        gain=min(gain,cap-original.true_peak)
    filters += [f"volume={gain}dB:precision=double"]
    if s.limiter:
        high=max(info.rate,min(192000,info.rate*4))
        filters += [f"aresample={high}",f"alimiter=limit={db(cap)}:attack=5:release=100:level=0:latency=1",f"aresample={info.rate}"]
    filters += [f"atrim=start={warm}:duration={duration}","asetpts=PTS-STARTPTS"]
    run(["-hide_banner","-nostdin","-v","error","-y","-ss",start-warm,"-i",path,"-map","0:a:0",
         "-t",duration,"-af",",".join(filters),"-c:a","pcm_f32le",dst])
    after=analyze(dst)
    if after.true_peak>s.ceiling:
        safe=folder/"preview-safe.wav"
        render(dst,safe,[f"volume={cap-after.true_peak}dB"]);dst=safe;after=analyze(dst)
    if after.true_peak>s.ceiling:raise RuntimeError("Preview true peak safety verification failed.")
    return Result(original,after,gain,"Estimated whole-recording gain; final render may differ. Trim/fades excluded.",probe(dst).duration,dst,start)
