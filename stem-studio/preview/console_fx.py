"""Streaming console. Preserve filter delays and gain envelopes across callbacks."""

import numpy as np
from scipy import signal


class Strip:
    def __init__(self, rate):
        self.rate = rate
        self.memory = {}
        self.coeff = {}

    def process(self, a, s):
        dry = a * 10 ** (s.get("input_db", 0) / 20)
        wet = dry
        active = set()
        if not s.get("bypass"):
            for key, hz in [
                ("hp", s.get("hp", 0)),
                ("low", 110),
                ("mid", s.get("mid_hz", 1000)),
                ("high", 8500),
            ]:
                db = s.get(key, 0)
                if not db:
                    continue
                active.add(key)
                if self.coeff.get(key, (None,))[0] != (hz, db):
                    if key == "hp":
                        b, c = signal.butter(2, hz, fs=self.rate, btype="highpass")
                    else:
                        A = 10 ** (db / 40)
                        w = 2 * np.pi * min(hz, self.rate * 0.45) / self.rate
                        q = np.sin(w) / 1.6
                        k = -2 * np.cos(w)
                        b, c = [1 + q * A, k, 1 - q * A], [1 + q / A, k, 1 - q / A]
                    self.coeff[key] = ((hz, db), b, c)
                _, b, c = self.coeff[key]
                wet, self.memory[key] = signal.lfilter(
                    b, c, wet, axis=0, zi=self.memory.get(key, np.zeros((2, 2)))
                )
            for key in ("gate", "comp"):
                if not s.get(key):
                    continue
                active.add(key)
                # Linked stereo detector, continuous exponential RMS and gain smoothing.
                env, gain = self.memory.get(key, ([0.0], [0.0]))
                k = np.exp(-1 / (self.rate * 0.005))
                power, env = signal.lfilter(
                    [1 - k], [1, -k], np.max(wet**2, axis=1), zi=env
                )
                db = 10 * np.log10(power + 1e-12)
                if key == "gate":
                    target = np.where(db < s.get("gate_db", -50), 0.001, 1.0)
                else:
                    target = 10 ** (
                        (
                            s.get("makeup", 0)
                            - np.maximum(0, db - s.get("threshold", -18))
                            * (1 - 1 / max(1, s.get("ratio", 3)))
                        )
                        / 20
                    )
                if key == "comp":
                    attack = np.exp(-1000 / (self.rate * max(1, s.get("attack", 15))))
                    release = np.exp(
                        -1000 / (self.rate * max(5, s.get("release", 120)))
                    )
                    prev = gain[0] if key in self.memory else 1.0
                    gains = np.empty_like(target)
                    for i, value in enumerate(target):
                        prev = value + (prev - value) * (
                            attack if value < prev else release
                        )
                        gains[i] = prev
                    gain = [prev]
                else:
                    gains, gain = signal.lfilter([1 - k], [1, -k], target, zi=gain)
                self.memory[key] = (env, gain)
                wet = wet * gains[:, None]
        for key in set(self.memory) - active:
            del self.memory[key]
        out = (dry + (wet - dry) * s.get("wet", 100) / 100) * 10 ** (
            s.get("db", 0) / 20
        )
        p = s.get("pan", 0)
        out *= np.array([min(1, 1 - p), min(1, 1 + p)])
        return out.astype(np.float32)
