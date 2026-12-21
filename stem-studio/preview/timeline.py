"""Dance decisions use native frame offsets. No rendered buffers in history."""

from pathlib import Path
import json, math, hashlib
import numpy as np
import engine as E

SR = 44100


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def write_new(path, data):
    with open(path, "x", encoding="utf8") as f:
        json.dump(data, f, allow_nan=False, indent=2)


class Song:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.original = E.decode(self.path)[0]
        self.original.setflags(write=False)
        self.identity = digest(self.path)
        self.history = [
            dict(
                title="Original",
                cuts=[],
                rate=1.0,
                fade_in=0.0,
                fade_out=0.0,
                normalize=False,
                bpm=0.0,
                one=0.0,
                markers=[],
                snap="Free",
                splice=8,
            )
        ]
        self.cursor = 0
        self.estimate = 0
        self.beats = []
        self.base = self.audio = self.original

    @property
    def state(self):
        return self.history[self.cursor]

    @property
    def duration(self):
        return len(self.audio) / SR

    def render(self, s):
        if (
            not 0.5 <= s["rate"] <= 2
            or not all(0 <= s[k] <= 600 for k in ("fade_in", "fade_out"))
            or not (s["bpm"] == 0 or 1 <= s["bpm"] <= 1000)
        ):
            raise ValueError("Invalid project settings")
        base = self.original
        for keep, i, j, ms, *cross in s["cuts"]:
            if not 0 <= i < j <= len(base) or not 0 <= ms <= 5000:
                raise ValueError("Invalid splice")
            if cross and cross[0]:
                n = cross[0]
                if keep or not 0 < n <= min(i, len(base) - j, 5 * SR):
                    raise ValueError("Invalid crossfade")
                blend = np.linspace(0, 1, n, dtype=np.float32)[:, None]
                base = np.concatenate(
                    (
                        base[: i - n],
                        base[i - n : i] * (1 - blend) + base[j : j + n] * blend,
                        base[j + n :],
                    )
                )
                continue
            base = (
                E.trim(base, SR, i / SR, j / SR)
                if keep
                else E.cut(base, SR, i / SR, j / SR, ms)
            )
            if not len(base):
                raise ValueError("Keep at least part of the song")
        a = E.TempoEdit.original(base).with_rate(SR, s["rate"]).audio
        if s.get("pitch", 0):
            if not -12 <= s["pitch"] <= 12:
                raise ValueError("Invalid pitch")
            import librosa

            a = librosa.effects.pitch_shift(a.T, sr=SR, n_steps=s["pitch"]).T.copy()
        if s["fade_in"] or s["fade_out"] or s["normalize"]:
            a = a.copy()
            for key, view in [("fade_in", a), ("fade_out", a[::-1])]:
                n = min(len(a), round(s[key] * SR))
                if n:
                    view[:n] *= np.linspace(0, 1, n)[:, None]
            peak = np.max(abs(a))
            if s["normalize"] and peak > 1e-8:
                a *= 10 ** (-1 / 20) / peak
        if np.max(abs(a)) > 1:
            a = a / np.max(abs(a))
        return base, a

    def edit(self, title, **changes):
        s = dict(self.state, **changes, title=title)
        if any(
            s.get(k) != self.state.get(k)
            for k in ("cuts", "rate", "fade_in", "fade_out", "normalize", "pitch")
        ):
            self.base, self.audio = self.render(s)
        self.history[self.cursor + 1 :] = [s]
        self.cursor += 1

    def move(self, index):
        if 0 <= index < len(self.history):
            self.base, self.audio = self.render(self.history[index])
            self.cursor = index

    def decision(self, x, y, keep, ms):
        if not 0 <= x < y <= self.duration + 1e-7:
            raise ValueError("Select a section first")
        scale = len(self.base) / len(self.audio)
        return self.state["cuts"] + [
            [keep, round(x * SR * scale), round(y * SR * scale), ms * scale]
        ]

    def target(self, seconds):
        if seconds <= 0:
            raise ValueError("Enter duration in seconds")
        rate = len(self.base) / SR / seconds
        if not 0.5 <= rate <= 2:
            raise ValueError(
                f"Requires {rate:.2%}. Supported range is 50–200%. No material removed."
            )
        return rate

    def grid(self):
        s = self.state
        if not s["bpm"]:
            raise ValueError("Analyze beats or enter BPM first")
        if self.beats and not s["cuts"] and s["bpm"] == self.estimate:
            return np.array(self.beats) / s["rate"]
        return (
            np.arange(s["one"] % (60 / s["bpm"]), len(self.base) / SR, 60 / s["bpm"])
            / s["rate"]
        )

    def snap(self, x, y, mode):
        if mode == "Free":
            return x, y
        beats = self.grid()
        if len(beats) < 2:
            raise ValueError("Selection is too short for beat snapping")
        return E.snap_cut(
            x,
            y,
            beats,
            mode,
            int(np.argmin(abs(beats - self.state["one"] / self.state["rate"]))),
        )

    def save(self, path, settings=None):
        write_new(
            path,
            dict(
                version=1,
                source=str(self.path),
                sha256=self.identity,
                state=dict(self.state, **(settings or {})),
                history=self.history,
                cursor=self.cursor,
                beats=self.beats,
                estimate=self.estimate,
            ),
        )

    @classmethod
    def load(cls, path, replacement=None):
        d = json.loads(Path(path).read_text(encoding="utf8"))
        if d["version"] != 1:
            raise ValueError("Unsupported Dance project version")
        p = Path(replacement or d["source"])
        if not p.is_file():
            raise FileNotFoundError(str(p))
        if digest(p) != d["sha256"]:
            raise ValueError("Selected media differs from original")
        song = cls(p)
        song.estimate = d["estimate"]
        song.beats = d["beats"]
        state = d["state"]
        bpm = state.get("bpm", 0.0)
        if (
            not (bpm == 0 or 1 <= bpm <= 1000)
            or not 0.5 <= state["rate"] <= 2
            or not all(0 <= state[k] <= 600 for k in ("fade_in", "fade_out"))
        ):
            raise ValueError("Invalid tempo or fades in project")
        song.edit(**state)
        if d.get("history"):
            cursor = d["cursor"]
            history = d["history"]
            if not isinstance(cursor, int) or not 0 <= cursor < len(history):
                raise ValueError("Invalid history position")
            history[cursor] = state
            song.cursor = cursor
            song.history = history
        return song


def rehearsal(a, bpm, count, click, first=0):
    if not (count or click):
        return a, 0
    if not 10 <= bpm <= 800:
        raise ValueError("Set the beat before rehearsal")
    interval = 60 * SR / bpm
    lead = round(4 * interval) if count else 0
    out = np.pad(a, ((lead, 0), (0, 0)))
    t = np.arange(int(0.035 * SR)) / SR
    for i in range(-4 if count else 0, math.ceil(len(a) / interval) if click else 0):
        pos = lead + round(i * interval + (first * SR if i >= 0 else 0))
        if pos >= len(out):
            break
        pulse = (
            0.22
            * np.sin(2 * np.pi * (1400 if i % 4 == 0 else 880) * t)
            * np.exp(-95 * t)
        )
        out[pos : pos + len(t)] += pulse[: len(out) - pos, None]
    return np.clip(out, -1, 1), lead
