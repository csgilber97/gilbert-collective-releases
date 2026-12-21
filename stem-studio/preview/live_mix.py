"""Development live monitor. Hardware I/O requires sounddevice/PortAudio."""

import threading
from studio_bus import Aux, level, automate
from console_fx import Strip
import numpy as np
import engine as E


class LiveMix:
    def __init__(self, rate=44100):
        self.loop_start = None
        self.strips = {}
        self.aux = {}
        self.stereo = {}
        self.reduction = 0.0
        self.device = None
        self.rate = rate
        self.lock = threading.Lock()
        self.stream = None
        self.tracks = []
        self.buses = {}
        self.master = {}
        self.pos = 0
        self.length = 0
        self.playing = False
        self.peaks = {}
        self.master_peak = -180.0
        self.error = ""

    def configure(self, tracks, buses, master):
        # Copy controls, not large audio buffers. Audio is immutable during playback.
        snap = [dict(t) for t in tracks]
        with self.lock:
            self.tracks = snap
            self.buses = {k: dict(v) for k, v in buses.items()}
            self.master = dict(master)
            self.length = max((len(t["audio"]) for t in snap), default=0)
            self.pos = min(self.pos, self.length)

    def seek(self, seconds):
        with self.lock:
            self.strips.clear()
            self.aux.clear()
            self.reduction = 0.0
            self.pos = max(0, min(self.length, round(seconds * self.rate)))

    def fx(self, key, a, s):
        if key not in self.strips:
            self.strips[key] = Strip(self.rate)
        return self.strips[key].process(a, s)

    def render(self):
        m = LiveMix(self.rate)
        m.configure(self.tracks, self.buses, self.master)
        if not m.length:
            raise ValueError("Add tracks first")
        m.playing = True
        audio = np.empty((m.length, 2), np.float32)
        for i in range(0, m.length, 1024):
            audio[i : i + 1024] = m.block(min(1024, m.length - i))
        return audio

    def block(self, frames):
        """Shared console for monitoring and export."""
        with self.lock:
            start = self.pos
            n = min(frames, max(0, self.length - start))
            out = np.zeros((frames, 2), np.float32)
            if not self.playing or not n:
                if not n:
                    self.playing = False
                self.peaks = {}
                self.master_peak = -180.0
                return out
            solo = any(t.get("solo") for t in self.tracks)
            groups = {}
            peaks = {}
            stereo = {}
            sends = {
                key: np.zeros((n, 2), np.float32)
                for key, v in self.buses.items()
                if "effect" in v
            }
            for i, t in enumerate(self.tracks):
                if t.get("mute") or (solo and not t.get("solo")):
                    continue
                a = t["audio"][start : start + n]
                if not len(a):
                    continue
                pre = self.fx(i, a, dict(t, db=0))
                a = (
                    pre
                    * 10 ** (t.get("db", 0) / 20)
                    * automate(t, start, len(a), self.rate)
                )
                stereo[i] = level(a)
                for send, target in sends.items():
                    amount = t.get(send, 0)
                    if t.get(send + " curve"):
                        x, y = zip(*t[send + " curve"])
                        amount = np.interp(
                            (start + np.arange(len(a))) / self.rate, x, y
                        )[:, None]
                    if np.any(amount):
                        signal = pre if t.get(send + " pre") else a
                        target[: len(signal)] += signal * (amount / 100)
                peaks[i] = E.peak_db(a)
                key = t.get("bus", "Direct")
                if key not in groups:
                    groups[key] = np.zeros((n, 2), np.float32)
                groups[key][: len(a)] += a
            for key, a in groups.items():
                s = self.buses.get(key, {})
                if not s.get("mute"):
                    processed = self.fx(("bus", key), a, s)
                    stereo[key] = level(processed)
                    out[:n] += processed
            for ident in list(self.aux):
                if ident[0] not in sends or self.buses[ident[0]]["effect"] != ident[1]:
                    del self.aux[ident]
            for key, a in sends.items():
                s = self.buses[key]
                ident = (key, s["effect"])
                if s.get("mute") or s.get("bypass"):
                    self.aux.pop(ident, None)
                    continue
                if ident not in self.aux:
                    if not np.any(a):
                        continue
                    self.aux[ident] = Aux(self.rate)
                processed = self.aux[ident].process(a, s, self.master.get("bpm", 120))
                processed = self.fx(("return", key), processed, s)
                stereo[key] = level(processed)
                out[:n] += processed
            out = self.fx("master", out, self.master)
            if self.master.get("mute"):
                out.fill(0)
            stereo["Master"] = level(out[:n])
            self.stereo = stereo
            self.peaks = peaks
            self.master_peak = E.peak_db(out)
            self.pos += n
            if self.pos >= self.length:
                if self.loop_start is None:
                    self.playing = False
                else:
                    self.pos = self.loop_start
                    while n < frames and self.pos < self.length:
                        size = min(frames - n, self.length - self.pos)
                        out[n : n + size] = self.tracks[0]["audio"][
                            self.pos : self.pos + size
                        ]
                        n += size
                        self.pos += size
                        if self.pos == self.length:
                            self.pos = self.loop_start
            limit = 10 ** (self.master.get("ceiling", 0) / 20)
            if "ceiling" in self.master and not self.master.get("bypass"):
                # Linked sample-peak limiter, instant attack and linear gain recovery.
                step = 1000 / (self.rate * max(5, self.master.get("limit_ms", 100)))
                idx = step * np.arange(1, len(out) + 1)
                required = 1 - limit / np.maximum(limit, np.max(abs(out), axis=1))
                loss = (
                    np.maximum.accumulate(np.maximum(self.reduction, required + idx))
                    - idx
                )
                self.reduction = max(0.0, float(loss[-1]))
                out *= 1 - loss[:, None]
            return np.clip(out, -limit, limit)

    def callback(self, outdata, frames, time_info, status):
        try:
            if status:
                self.error = str(status)
            outdata[:] = self.block(frames)
        except Exception as e:
            outdata.fill(0)
            self.error = str(e)
            self.playing = False

    def play(self):
        if not self.length:
            return
        if self.stream is None:
            import sounddevice as sd

            stream = sd.OutputStream(
                device=self.device,
                samplerate=self.rate,
                channels=2,
                dtype="float32",
                blocksize=1024,
                callback=self.callback,
            )
            try:
                stream.start()
            except Exception:
                stream.close()
                raise
            self.stream = stream
        with self.lock:
            if self.pos >= self.length:
                self.pos = 0
                self.strips.clear()
                self.aux.clear()
                self.reduction = 0.0
            self.playing = True

    def pause(self):
        with self.lock:
            self.playing = False

    def stop(self):
        self.pause()
        self.seek(0)
        if self.stream is not None:
            stream = self.stream
            self.stream = None
            try:
                stream.abort()
            finally:
                stream.close()
