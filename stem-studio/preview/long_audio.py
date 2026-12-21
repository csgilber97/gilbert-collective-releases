"""Disk-backed, overlapping Demucs inference with automatic memory recovery."""

from pathlib import Path
from collections import deque
from contextlib import contextmanager
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np
import soundfile as sf
import engine as E

SR = 44100
PAD = 2 * SR
BLOCK = 65536
MIN_CORE = 15 * SR
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MEMORY_ERROR = re.compile(
    r"out of memory|not enough memory|cannot allocate memory|failed to allocate|can't allocate memory|alloc_cpu\.cpp|DefaultCPUAllocator|MemoryError|CUDA error: memory allocation",
    re.I,
)


class Cancelled(Exception):
    pass


class MemoryPressure(RuntimeError):
    pass


def check_stop(stop):
    if stop.is_set():
        raise Cancelled()


def available_memory():
    """Windows: limit by both available physical RAM and remaining commit."""
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (name, ctypes.c_uint64)
                for name in (
                    "total",
                    "physical",
                    "page_total",
                    "commit",
                    "virtual_total",
                    "virtual",
                    "extended",
                )
            ]

        stats = Status()
        stats.length = ctypes.sizeof(stats)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats)):
            return min(stats.physical, stats.commit)
    else:
        try:
            values = dict(
                line.split(":", 1)
                for line in Path("/proc/meminfo").read_text().splitlines()
            )
            return int(values["MemAvailable"].split()[0]) * 1024
        except (OSError, KeyError, ValueError):
            pass
    return None


def chunk_frames():
    free = available_memory()
    gib = free / 1024**3 if free is not None else 6
    # Conservative cap even on large-memory machines. The model's GPU segment
    # length is independent of the disk-backed recording section length.
    return SR * (300 if gib >= 16 else 180 if gib >= 8 else 90 if gib >= 4 else 45)


def plan_intervals(total, size):
    if total <= 0 or size <= 0:
        raise ValueError("Invalid audio length")
    ranges = [[a, min(total, a + size)] for a in range(0, total, size)]
    if len(ranges) > 1 and ranges[-1][1] - ranges[-1][0] < MIN_CORE:
        ranges[-2][1] = total
        ranges.pop()
    return ranges


def atomic_json(path, value):
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temp.replace(path)


@contextmanager
def job_lock(folder):
    with (folder / "processing.lock").open("a+b") as lock:
        lock.seek(0, os.SEEK_END)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise RuntimeError(
                "This recording is already processing in another window"
            ) from e
        yield


def expected_stems(model, two):
    if two:
        return ("vocals", "no_vocals")
    if model == "htdemucs_6s":
        return ("drums", "bass", "guitar", "piano", "other", "vocals")
    return ("drums", "bass", "other", "vocals")


def valid_audio(path, frames=None):
    try:
        info = sf.info(str(path))
        return (
            info.frames > 0
            and (frames is None or info.frames == frames)
            and info.channels == 2
            and info.samplerate == SR
        )
    except (RuntimeError, OSError, ValueError):
        return False


def normalise(src, start, end, cache, stop, proc_hook):
    path = cache / "source.wav"
    meta = cache / "source.json"
    if meta.exists():
        try:
            if valid_audio(path, json.loads(meta.read_text())["frames"]):
                return path
        except (ValueError, OSError, KeyError):
            pass
    temp = cache / "source-part.wav"
    cmd = [E.exe("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(src)]
    if start is not None:
        cmd += ["-ss", str(start), "-t", str(end - start)]
    cmd += [
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "2",
        "-ar",
        str(SR),
        "-c:a",
        "pcm_f32le",
        "-rf64",
        "auto",
        str(temp),
    ]
    check_stop(stop)
    # stderr is a file, avoiding a full pipe if FFmpeg encounters repeated errors.
    with (cache / "decode.log").open("wb") as err:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=err, creationflags=FLAGS
        )
        proc_hook(proc)
        try:
            rc = proc.wait()
        finally:
            proc_hook(None)
    check_stop(stop)
    if rc or not valid_audio(temp):
        raise RuntimeError(
            "Audio preparation failed. Check source and free disk space. "
            + (cache / "decode.log").read_text(errors="replace")[-500:]
        )
    temp.replace(path)
    atomic_json(meta, {"frames": sf.info(str(path)).frames})
    return path


def context(span, total):
    a, b = span
    return max(0, a - PAD), min(total, b + PAD)


def write_section(source, target, lo, hi, stop):
    peak = 0.0
    with sf.SoundFile(str(source)) as inp, sf.SoundFile(
        str(target), "w", samplerate=SR, channels=2, subtype="FLOAT"
    ) as out:
        inp.seek(lo)
        remaining = hi - lo
        while remaining:
            check_stop(stop)
            data = inp.read(min(BLOCK, remaining), dtype="float32", always_2d=True)
            if not len(data):
                raise IOError("Unexpected end of source")
            if not np.isfinite(data).all():
                raise ValueError("Source contains non-finite samples")
            peak = max(peak, float(np.max(np.abs(data))))
            out.write(data)
            remaining -= len(data)
    return peak


def infer(
    source,
    directory,
    model,
    device,
    shifts,
    two,
    stop,
    emit_log,
    progress,
    proc_hook,
    segment=None,
):
    env = os.environ.copy()
    env["TORCH_HOME"] = str(Path.home() / "StemStudio" / "AIModels")
    env["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    cmd = [
        str(exe),
        "-u",
        str(Path(__file__).with_name("demucs_float.py")),
        "-n",
        model,
        "-d",
        device,
        "--float32",
        "--shifts",
        str(shifts),
        "-o",
        str(directory),
    ]
    if segment:
        cmd += ["--segment", str(segment)]
    if two:
        cmd += ["--two-stems", "vocals"]
    cmd += [str(source)]
    check_stop(stop)
    p = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf8",
        errors="replace",
        creationflags=FLAGS,
    )
    proc_hook(p)
    lines = deque(maxlen=35)
    last, cycle = 0, 0
    passes = (4 if model == "htdemucs_ft" else 1) * max(1, int(shifts))
    try:
        for line in p.stdout:
            lines.append(line)
            emit_log(line)
            m = re.search(r"(\d{1,3})%\|", line)
            if m:
                value = int(m[1])
                if value < last:
                    cycle += 1
                last = value
                progress(min(0.99, (cycle + value / 100) / passes))
            if stop.is_set() and p.poll() is None:
                p.terminate()
        rc = p.wait()
    finally:
        proc_hook(None)
    check_stop(stop)
    if rc:
        detail = "".join(lines)[-4000:]
        if MEMORY_ERROR.search(detail) or (rc & 0xFFFFFFFF) in (0xC0000017, 0xC000012D):
            raise MemoryPressure(detail)
        raise RuntimeError(f"Demucs exit {rc}: {detail[-700:]}")
    return directory / model / source.stem


def verified(folder, names, frames):
    return (folder / "verified.json").is_file() and all(
        valid_audio(folder / (n + ".wav"), frames) for n in names
    )


def process_section(
    source,
    cache,
    span,
    total,
    model,
    device,
    shifts,
    two,
    names,
    stop,
    log,
    progress,
    proc_hook,
    segment=None,
):
    a, b = span
    lo, hi = context(span, total)
    target = cache / f"chunk-{a}-{b}"
    if verified(target, names, hi - lo):
        log(f"Resume: using completed section {a/SR:.1f}–{b/SR:.1f}s")
        return target
    # Only this job's disposable staging directory is removed on failure.
    with tempfile.TemporaryDirectory(prefix="attempt-", dir=cache) as tmp:
        tmp = Path(tmp)
        segment_file = tmp / "segment.wav"
        peak = write_section(source, segment_file, lo, hi, stop)
        if not peak:
            folder = tmp / model / segment_file.stem
            folder.mkdir(parents=True)
            for name in names:
                shutil.copyfile(segment_file, folder / (name + ".wav"))
            log("Silent section • preserving its duration in every stem")
        else:
            folder = infer(
                segment_file,
                tmp,
                model,
                device,
                shifts,
                two,
                stop,
                log,
                progress,
                proc_hook,
                segment,
            )
        check_stop(stop)
        if not all(valid_audio(folder / (n + ".wav"), hi - lo) for n in names):
            raise RuntimeError(
                "Demucs output is missing a stem or has the wrong sample length"
            )
        atomic_json(folder / "verified.json", {"frames": hi - lo})
        if target.exists():
            shutil.rmtree(target)
        folder.replace(target)
    return target


def assemble(cache, ranges, total, names, output, label, stop, log, progress):
    """Stream one stem at a time. Crossfade in the next core without shifting length."""
    output.mkdir(exist_ok=True)
    if shutil.disk_usage(cache).free < total * len(names) * 8 + 16 * 1024**2:
        raise RuntimeError(
            "Not enough disk space to join stems. Free disk space and run again to reuse completed sections."
        )
    with tempfile.TemporaryDirectory(prefix="assemble-", dir=cache) as tmp:
        tmp = Path(tmp)
        paths = []
        for ni, name in enumerate(names):
            target = tmp / (name + ".wav")
            with sf.SoundFile(
                str(target),
                "w",
                samplerate=SR,
                channels=2,
                subtype="FLOAT",
                format="RF64" if total * 8 > 4_000_000_000 else "WAV",
            ) as sink:
                for ci, span in enumerate(ranges):
                    check_stop(stop)
                    a, b = span
                    lo, hi = context(span, total)
                    current = cache / f"chunk-{a}-{b}" / (name + ".wav")
                    with sf.SoundFile(str(current)) as track:
                        track.seek(a - lo)
                        remaining = b - a
                        if ci:
                            previous = ranges[ci - 1]
                            pl, ph = context(previous, total)
                            overlap = min(PAD, remaining, ph - a)
                            if overlap:
                                with sf.SoundFile(
                                    str(
                                        cache
                                        / f"chunk-{previous[0]}-{previous[1]}"
                                        / (name + ".wav")
                                    )
                                ) as prior:
                                    prior.seek(a - pl)
                                    old = prior.read(
                                        overlap, dtype="float32", always_2d=True
                                    )
                                new = track.read(
                                    overlap, dtype="float32", always_2d=True
                                )
                                ramp = np.linspace(0, 1, overlap, dtype=np.float32)[
                                    :, None
                                ]
                                sink.write(old * (1 - ramp) + new * ramp)
                                remaining -= overlap
                        while remaining:
                            check_stop(stop)
                            data = track.read(
                                min(BLOCK, remaining), dtype="float32", always_2d=True
                            )
                            if not len(data):
                                raise IOError("Incomplete checkpoint")
                            sink.write(data)
                            remaining -= len(data)
            if not valid_audio(target, total):
                raise IOError("Assembled stem length mismatch")
            paths.append(target)
            progress(95 + 4 * (ni + 1) / len(names))
        check_stop(stop)
        # Keep any prior user's exports, even after an interrupted final publish.
        result = []
        for p in paths:
            name = E.safe_name(label) + " - " + p.stem.title()
            final = output / (name + ".wav")
            if final.exists():
                final = output / (name + "_" + str(time.time_ns()) + ".wav")
            p.replace(final)
            result.append(final)
        return result


def separate(
    src,
    start,
    end,
    label,
    model,
    device,
    shifts,
    two,
    work,
    output,
    stop,
    log,
    progress,
    proc_hook,
):
    cache = work / "memory-managed-v1"
    cache.mkdir(parents=True, exist_ok=True)
    names = expected_stems(model, two)
    with job_lock(cache):
        source = normalise(src, start, end, cache, stop, proc_hook)
        total = sf.info(str(source)).frames
        plan = cache / "plan.json"
        if plan.exists():
            ranges = json.loads(plan.read_text())["ranges"]
            if (
                not ranges
                or ranges[0][0] != 0
                or ranges[-1][1] != total
                or any(a >= b for a, b in ranges)
                or any(x[1] != y[0] for x, y in zip(ranges, ranges[1:]))
            ):
                raise ValueError("Invalid saved section plan")
        else:
            ranges = plan_intervals(total, chunk_frames())
            atomic_json(plan, {"ranges": ranges})
        free = available_memory()
        log(
            f"Automatic memory mode: {total/SR/60:.1f} min; {len(ranges)} sections; "
            + (
                f"{free/1024**3:.1f} GiB available RAM/commit"
                if free is not None
                else "conservative memory budget"
            )
        )
        i = 0
        chosen = device
        segment = None
        while i < len(ranges):
            check_stop(stop)
            a, b = ranges[i]
            log(
                f"Section {i+1}/{len(ranges)} • {a/SR:.1f}–{b/SR:.1f}s • {chosen.upper()} • {shifts} passes"
            )
            progress(95 * a / total)
            try:
                process_section(
                    source,
                    cache,
                    [a, b],
                    total,
                    model,
                    chosen,
                    shifts,
                    two,
                    names,
                    stop,
                    log,
                    lambda p: progress(95 * (a + p * (b - a)) / total),
                    proc_hook,
                    segment,
                )
            except MemoryPressure as exc:
                check_stop(stop)
                gpu_oom = (
                    "cuda" in str(exc).lower()
                    and "defaultcpuallocator" not in str(exc).lower()
                    and "alloc_cpu.cpp" not in str(exc).lower()
                )
                if gpu_oom and chosen == "cuda" and segment is None:
                    segment = 4
                    log(
                        "GPU memory pressure • retry with a smaller internal GPU segment"
                    )
                    continue
                if b - a >= 2 * MIN_CORE:
                    mid = (a + b) // 2
                    ranges[i : i + 1] = [[a, mid], [mid, b]]
                    atomic_json(plan, {"ranges": ranges})
                    log(
                        "Memory pressure • automatically halving this section; completed sections preserved"
                    )
                    continue
                if gpu_oom and chosen == "cuda":
                    chosen = "cpu"
                    segment = None
                    log(
                        "GPU memory pressure at minimum section size • continuing on CPU with the same model and passes"
                    )
                    continue
                raise RuntimeError(
                    "Memory still unavailable at the minimum section size. Close other memory-heavy applications or check Windows paging file. Completed sections are saved."
                ) from exc
            i += 1
            progress(95 * b / total)
        log("Joining verified sections into full-length stems…")
        return assemble(cache, ranges, total, names, output, label, stop, log, progress)
