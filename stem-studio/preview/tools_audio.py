"""Local-only exports and conservative, optional recording tools."""

import base64, html, tempfile, queue, threading
from pathlib import Path
import numpy as np
from scipy import signal, ndimage
import engine as E
from timeline import SR


def player(path, title, a):
    """Embed a single AAC track. Never start a server or upload music."""
    with tempfile.TemporaryDirectory() as folder:
        audio = Path(folder) / "dance.m4a"
        E.export_audio(audio, a, SR)
        encoded = base64.b64encode(audio.read_bytes()).decode("ascii")
    with open(path, "x", encoding="utf8") as f:
        f.write(
            """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Dance Player</title>
<style>body{background:#10141b;color:#e8edf4;font:17px system-ui;margin:10vh auto;padding:6vw;max-width:34rem}b{color:#38ce89;letter-spacing:.15em}h1{overflow-wrap:anywhere}audio{width:100%}section{display:flex;gap:10px;margin-top:30px}button{border:0;border-radius:16px;background:#252d39;color:white;flex:1;padding:2rem .5rem;font:bold 22px system-ui}#toggle{flex:2;background:#38ce89;color:#10141b}</style>
<b>STEM STUDIO  /  DANCE PLAYER</b><h1>"""
            + html.escape(title)
            + """</h1><audio controls playsinline src="data:audio/mp4;base64,"""
            + encoded
            + """"></audio>
<section><button id="back">−10 s</button><button id="toggle">Play</button></section>
<script>
const a=document.querySelector('audio'), b=document.querySelector('#toggle');
const back=()=>a.currentTime=Math.max(0,a.currentTime-10);
document.querySelector('#back').onclick=back;
b.onclick=()=>a.paused?a.play():a.pause();
a.onplay=()=>b.textContent='Pause';a.onpause=()=>b.textContent='Play';
if('mediaSession' in navigator){
navigator.mediaSession.setActionHandler('seekbackward',back);
navigator.mediaSession.setActionHandler('play',()=>a.play());
navigator.mediaSession.setActionHandler('pause',()=>a.pause());
}
</script>"""
        )


def reduce_tail(a, amount):
    """Mild late-energy attenuation. Linked masks protect stereo placement."""
    if not amount or len(a) < 2048:
        return a
    result = np.empty_like(a)
    pad = SR
    for i in range(0, len(a), SR * 12):
        j = min(len(a), i + SR * 12)
        left = max(0, i - pad)
        segment = a[left : j + pad]
        _, _, z = signal.stft(segment.T, fs=SR, nperseg=2048, noverlap=1536)
        power = np.mean(abs(z) ** 2, axis=0)
        late = signal.lfilter([0.07], [1, -0.93], power, axis=-1)
        late = np.pad(late, ((0, 0), (6, 0)))[:, : power.shape[1]]
        mask = 1 - 0.45 * amount / 100 * ndimage.gaussian_filter(
            np.minimum(1, late / (power + 1e-12)), (2, 2)
        )
        _, out = signal.istft(z * mask, fs=SR, nperseg=2048, noverlap=1536)
        result[i:j] = out.T[i - left : j - left]
    return result


def drum_layers(path, dest):
    """Experimental frequency/transient guides. Sum reconstructs the supplied drum stem."""
    a = E.decode(path)[0]
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)

    def low(f):
        return signal.sosfilt(
            signal.butter(4, f, fs=SR, output="sos"), a, axis=0
        ).astype("float32")

    bass = low(135)
    mid = low(5300) - bass

    def hits(b):
        level = np.max(abs(b), axis=1)

        def avg(ms):
            k = np.exp(-1000 / (SR * ms))
            return signal.lfilter([1 - k], [1, -k], level)

        weight = np.clip((avg(6) - avg(100) * 0.65) / (avg(100) + 1e-6), 0, 1)
        return (b * weight[:, None]).astype("float32")

    kick = hits(bass)
    snare = hits(mid)
    files = []
    for name, x in [
        ("Kick guide", kick),
        ("Snare guide", snare),
        ("Remaining drums", a - kick - snare),
    ]:
        p = dest / (name + ".wav")
        E.export_audio(p, x, SR)
        files.append(str(p))
    return files


def read_cover(path):
    p = E.run_hidden(
        [E.exe("tesseract"), str(path), "stdout"],
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
    )
    if p.returncode:
        raise ValueError(p.stderr)
    return p.stdout.strip()


class Capture:
    """Bounded producer queue keeps file writes outside the PortAudio callback."""

    def __init__(self, file):
        self.file = file
        self.buffers = queue.Queue(128)
        self.warning = ""
        self.peak = -180.0
        self.failed = False
        self.writer = threading.Thread(target=self.consume, daemon=True)
        self.writer.start()

    def consume(self):
        try:
            while True:
                block = self.buffers.get()
                if block is None:
                    break
                self.file.write(block)
        except Exception as e:
            self.failed = True
            self.warning = str(e)
        finally:
            self.file.close()

    def callback(self, a, n, t, status):
        if self.failed:
            return
        self.peak = E.peak_db(a)
        if status or self.peak >= -0.01:
            self.warning = str(status) or "CLIP"
        try:
            self.buffers.put_nowait(a.copy())
        except queue.Full:
            self.warning = "Recording interrupted: storage too slow"
            self.failed = True

    def finish(self):
        while self.writer.is_alive():
            try:
                self.buffers.put(None, timeout=0.1)
                break
            except queue.Full:
                pass
        self.writer.join()


def sustained_layers(path, dest):
    """Isolate persistent harmonic energy for organ review. Other sustained instruments bleed through."""
    a = E.decode(path)[0]
    if len(a) < 4096:
        raise ValueError("Choose a longer recording")
    result = np.empty_like(a)
    for i in range(0, len(a), SR * 12):
        j = min(len(a), i + SR * 12)
        left = max(0, i - SR)
        f, _, z = signal.stft(a[left : j + SR].T, fs=SR, nperseg=4096, noverlap=3072)
        mag = np.mean(abs(z), axis=0)
        sustained = ndimage.median_filter(mag, size=(1, 15))
        broadband = ndimage.median_filter(mag, size=(15, 1))
        mask = (sustained**2) / (sustained**2 + broadband**2 + 1e-12)
        mask *= np.minimum(1, sustained / (mag + 1e-8))
        mask *= (
            np.clip((f - 40) / 70, 0, 1)[:, None]
            * np.clip((10000 - f) / 3000, 0, 1)[:, None]
        )
        _, out = signal.istft(z * mask, fs=SR, nperseg=4096, noverlap=3072)
        result[i:j] = out.T[i - left : j - left]
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    files = []
    for name, x in [("Sustained guide", result), ("Remaining instruments", a - result)]:
        p = dest / (name + ".wav")
        E.export_audio(p, x, SR)
        files.append(str(p))
    return files
