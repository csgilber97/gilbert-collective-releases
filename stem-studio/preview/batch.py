"""Non-destructive extraction queue and live set helpers."""

import re, json, hashlib, subprocess
from pathlib import Path
import engine as E
import long_audio as L
import shutil

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def duration(path):
    p = subprocess.run(
        [
            E.exe("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        creationflags=FLAGS,
    )
    if p.returncode:
        raise RuntimeError(p.stderr)
    n = float(p.stdout.strip())
    if not 0 < n < float("inf"):
        raise ValueError("Invalid duration")
    return n


def split_candidates(path):
    p = subprocess.run(
        [
            E.exe("ffmpeg"),
            "-nostdin",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "silencedetect=noise=-35dB:d=1.2",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        errors="replace",
        creationflags=FLAGS,
    )
    if p.returncode:
        raise RuntimeError(p.stderr[-2000:])
    end = duration(path)
    points = []
    for line in p.stderr.splitlines():
        m = re.search(r"silence_end:\s*([\d.]+).*silence_duration:\s*([\d.]+)", line)
        if m:
            x = float(m[1]) - float(m[2]) / 2
            if 10 < x < end - 10 and (not points or x - points[-1] >= 20):
                points.append(x)
    return points


def scan(folder, recursive, out):
    folder = Path(folder).resolve()
    out = Path(out).resolve()
    if folder == out:
        raise ValueError("Choose a separate output folder")
    return sorted(
        p
        for p in (folder.rglob("*") if recursive else folder.iterdir())
        if p.is_file()
        and p.suffix.lower() in E.AUDIO
        and not p.resolve().is_relative_to(out)
    )


def sections(source, points, names=None):
    end = duration(source)
    points = [0.0] + [float(p) for p in points] + [end]
    if any(b <= a for a, b in zip(points, points[1:])):
        raise ValueError("Markers must increase and be inside the recording")
    return [
        (
            Path(source),
            a,
            b,
            (
                names[i]
                if names and i < len(names) and names[i].strip()
                else f"Song {i+1:02d}"
            ),
        )
        for i, (a, b) in enumerate(zip(points, points[1:]))
    ]


def run(items, base, model, device, shifts, two, stop, emit, proc_hook):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    results = []
    failures = []
    for i, (src, start, end, label) in enumerate(items):
        if stop.is_set():
            break
        src = Path(src).resolve()
        st = src.stat()
        key = hashlib.sha256(
            json.dumps(
                [
                    str(src),
                    st.st_size,
                    st.st_mtime_ns,
                    start,
                    end,
                    label,
                    model,
                    device,
                    shifts,
                    two,
                ]
            ).encode()
        ).hexdigest()[:12]
        dest = base / f"{E.safe_name(label)}_{key}"
        manifest = dest / "complete.json"
        work = dest / "_work"
        output = dest / "Stems"

        def progress(p):
            emit("progress", (i, len(items), p, label))

        progress(0)
        try:
            work.mkdir(parents=True, exist_ok=True)
            with L.job_lock(work):
                if manifest.is_file():
                    paths = [
                        dest / x for x in json.loads(manifest.read_text())["files"]
                    ]
                    if paths and all(
                        p.is_file() and p.stat().st_size > 44 for p in paths
                    ):
                        results.extend(paths)
                        progress(100)
                        continue
                output.mkdir(exist_ok=True)
                paths = L.separate(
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
                    lambda m: emit("log", m),
                    progress,
                    proc_hook,
                )
                temp = dest / "complete.tmp"
                temp.write_text(
                    json.dumps(
                        {
                            "source": str(src),
                            "start": start,
                            "end": end,
                            "model": model,
                            "files": [str(p.relative_to(dest)) for p in paths],
                        },
                        indent=2,
                    )
                )
                temp.replace(manifest)
                results.extend(paths)
                progress(100)
                emit("log", f"Completed: {label}\n")
                # Checkpoints are only cleared after the published manifest is committed.
                # Retain the normalised source/chunks until completion; completed cache is disposable.
                shutil.rmtree(work / "memory-managed-v1", ignore_errors=True)
        except Exception as ex:
            if stop.is_set():
                break
            failures.append((label, str(ex)))
            emit("log", f"FAILED {label}: {ex}\n")
        finally:
            proc_hook(None)
    return results, failures, stop.is_set()
