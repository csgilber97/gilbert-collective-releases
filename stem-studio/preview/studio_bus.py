"""Shared, stateful stereo sends and returns for the live and offline mixer."""

import re
import numpy as np
from scipy.signal import lfilter

ORDER = ("drums", "bass", "guitar", "piano", "other", "vocals")
COLORS = ("#ffb667", "#66bcff", "#43d9bb", "#fe8bb5", "#b4c5d2", "#c6a0ff")
EFFECTS = ["Reverb", "Delay", "Chorus", "Flanger", "Width"]
DIVISIONS = {"Quarter": 1, "Eighth": 0.5, "Dotted eighth": 0.75, "Triplet": 1 / 3}


def instrument(name):
    key = re.sub(r"_\d+$", "", name.lower().split(" - ")[-1])
    return ORDER.index(key) if key in ORDER else 4


def returns():
    return {
        f"FX {i+1}": dict(
            effect=fx,
            db=-6.0,
            pan=0.0,
            mute=False,
            decay=1.7,
            size=80,
            damp=35,
            predelay=12,
            delay=320,
            feedback=28,
            division="Free",
            depth=45,
            hz=0.55,
            width=135,
            wet=100,
        )
        for i, fx in enumerate(EFFECTS[:2])
    }


class Aux:
    def __init__(self, rate):
        self.rate = rate
        self.lines = {}
        self.phase = 0
        self.tone = {}

    def line(self, key, a, seconds, feedback=0, damp=0):
        n = max(1, round(seconds * self.rate))
        if key not in self.lines or len(self.lines[key][0]) != n:
            self.lines[key] = (np.zeros((n, 2), np.float32), 0)
            self.tone[key] = np.zeros((1, 2))
        ring, j = self.lines[key]
        out = np.empty_like(a)
        i = 0
        while i < len(a):
            k = min(n - j, len(a) - i)
            v = ring[j : j + k]
            out[i : i + k] = v
            if damp:
                v, self.tone[key] = lfilter(
                    [1 - damp], [1, -damp], v, axis=0, zi=self.tone[key]
                )
            ring[j : j + k] = a[i : i + k] + feedback * v
            j = (j + k) % n
            i += k
        self.lines[key] = (ring, j)
        return out

    def process(self, a, s, bpm):
        kind = s["effect"]
        if kind == "Delay":
            div = DIVISIONS.get(s["division"])
            sec = 60 * div / max(20, bpm) if div else s["delay"] / 1000
            return self.line("echo", a, sec, s["feedback"] / 100, s["damp"] / 100)
        if kind == "Width":
            mid = a.mean(axis=1, keepdims=True)
            return mid + (a - mid) * s["width"] / 100
        if kind in ("Chorus", "Flanger"):
            n = round(0.05 * self.rate)
            history = self.lines.get("mod", np.zeros((n, 2), np.float32))
            buf = np.concatenate((history, a))
            self.lines["mod"] = buf[-n:].copy()
            idx = np.arange(len(a))
            phase = self.phase + idx * s["hz"] / self.rate
            self.phase = (self.phase + len(a) * s["hz"] / self.rate) % 1
            out = np.empty_like(a)
            for c in (0, 1):
                lag = (0.019 if kind == "Chorus" else 0.003) * (
                    1 + 0.009 * s["depth"] * np.sin(2 * np.pi * (phase + 0.25 * c))
                )
                out[:, c] = np.interp(
                    n + idx - lag * self.rate, np.arange(len(buf)), buf[:, c]
                )
            return out
        if s["predelay"]:
            a = self.line("pre", a, s["predelay"] / 1000)
        total = np.zeros_like(a)
        for i, d in enumerate((0.0297, 0.0371, 0.0411, 0.0437, 0.0531, 0.0593)):
            sec = d * (0.5 + s["size"] / 125)
            wet = self.line(
                i, a, sec, 10 ** (-3 * sec / max(0.1, s["decay"])), s["damp"] / 100
            )
            total += wet[:, ::-1] if i % 2 else wet
        return total / 3


def level(a):
    return 20 * np.log10(np.max(np.abs(a), axis=0) + 1e-9)


def automate(t, start, n, sr):
    points = t.get("automation", [])
    if not points:
        return 1
    x, y = zip(*points)
    return np.interp((start + np.arange(n)) / sr, x, y)[:, None].astype("f")
