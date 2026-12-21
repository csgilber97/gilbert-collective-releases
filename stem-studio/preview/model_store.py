"""Fetch official Demucs checkpoints with resume, retries and hash checks."""

import hashlib, http.client
from pathlib import Path
import subprocess
import sys
import urllib.request
import urllib.error

FILES = {
    "htdemucs": ["955717e8-8726e21a.th"],
    "htdemucs_ft": [
        "f7e0c4bc-ba3fe64a.th",
        "d12395a8-e57c48e6.th",
        "92cfc3b6-ef3bcb9c.th",
        "04573f0d-f3cf25b2.th",
    ],
    "htdemucs_6s": ["5c90dfd2-34c22ccb.th"],
}
URL = "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/"
CACHE = Path.home() / "StemStudio" / "AIModels" / "hub" / "checkpoints"


def valid(path, name):
    if not path.is_file():
        return False
    with path.open("rb") as fp:
        return (
            hashlib.file_digest(fp, "sha256")
            .hexdigest()
            .startswith(name.split("-")[1].split(".")[0])
        )


def ensure(models, stop, log):
    CACHE.mkdir(parents=True, exist_ok=True)
    for name in dict.fromkeys(f for model in models for f in FILES[model]):
        target = CACHE / name
        if valid(target, name):
            log("Verified " + name)
            continue
        partial = CACHE / (name + ".part")
        for attempt in range(6):
            if stop.is_set():
                return False
            try:
                start = partial.stat().st_size if partial.exists() else 0
                req = urllib.request.Request(
                    URL + name, headers={"Range": f"bytes={start}-"} if start else {}
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    if resp.status != 206:
                        start = 0
                    elif not resp.headers.get("Content-Range", "").startswith(
                        f"bytes {start}-"
                    ):
                        partial.unlink(missing_ok=True)
                        raise IOError("Unexpected download range")
                    total = start + int(resp.headers.get("Content-Length", 0))
                    with partial.open("ab" if start else "wb") as fp:
                        while data := resp.read(1024 * 512):
                            if stop.is_set():
                                return False
                            fp.write(data)
                            if fp.tell() > 256 * 1024**2:
                                raise IOError("Unexpected checkpoint size")
                            if fp.tell() // 524288 % 8 == 0:
                                log(
                                    f"{name} • {fp.tell()/1048576:.1f} / {total/1048576:.1f} MB"
                                )
                if not valid(partial, name):
                    if partial.stat().st_size >= total:
                        partial.unlink()
                    raise IOError("Incomplete or invalid checkpoint")
                partial.replace(target)
                log("Verified " + name)
                break
            except (OSError, urllib.error.URLError, http.client.HTTPException) as exc:
                if getattr(exc, "code", None) == 416:
                    partial.unlink(missing_ok=True)
                if attempt == 5:
                    raise RuntimeError(
                        f"{name}: {exc}. Retry from AI Separation."
                    ) from exc
                log(f"{name} • retry {attempt+1}/5 • {exc}")
                if stop.wait(2**attempt):
                    return False
    return not stop.is_set()


def gpu():
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    try:
        run = subprocess.run(
            [
                str(exe),
                "-c",
                'import torch; print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")',
            ],
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return run.stdout.strip() if not run.returncode else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""
