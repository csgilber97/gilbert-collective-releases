"""Update application files using the already-installed private Python runtime."""

from pathlib import Path
import sys
import os
import subprocess
import json
import studio_updates as U

# Restricted to audio/GUI dependencies. Never upgrade or replace torch, torchaudio
# or CUDA: the user may have installed their own compatible GPU build.
DEPENDENCIES = {
    "PySide6.QtWidgets": "PySide6-Essentials==6.8.3",
    "numpy": "numpy<2",
    "scipy": "scipy>=1.12,<2",
    "soundfile": "soundfile>=0.12,<1",
    "sounddevice": "sounddevice>=0.5,<1",
    "librosa": "librosa==0.11.0",
    "PIL": "Pillow",
}


def check_import(name):
    return (
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import importlib,sys; importlib.import_module(sys.argv[1])",
                name,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def ensure_dependencies():
    missing = [
        package for module, package in DEPENDENCIES.items() if not check_import(module)
    ]
    if missing:
        print(
            "Installing only missing application dependencies:",
            ", ".join(missing),
            flush=True,
        )
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--upgrade-strategy",
                "only-if-needed",
                *missing,
            ],
            check=True,
        )
    failed = [module for module in DEPENDENCIES if not check_import(module)]
    if failed:
        raise RuntimeError(
            "Could not load required application dependencies: " + ", ".join(failed)
        )
    print(
        "Application dependencies verified. Existing Torch/CUDA packages left in place.",
        flush=True,
    )


def main():
    base = Path(sys.executable).resolve().parent.parent
    source = base / "source"
    if not (source / "app.py").is_file() or not (base / "StemStudio.exe").is_file():
        raise SystemExit("Existing Stem Studio installation not found.")
    stage = Path(__file__).resolve().parent
    m = json.loads((stage / U.MANIFEST).read_text(encoding="utf-8"))
    U.verify(stage, m, m["channel"])
    current=U.version(source)["sequence"]
    if current == m["sequence"]:
        print(m["version"] + " is already installed.", flush=True)
        return
    if current not in tuple(range(3, m["sequence"])):
        raise SystemExit(
            "Update requires an earlier supported Preview installation. Installed: "
            + U.version(source)["version"]
        )
    if any(s["status"] == "pending" for _, s in U.backups(source)):
        raise SystemExit(
            "An interrupted update needs recovery first. Use Restore backup."
        )
    os.environ["PATH"] = str(base / "ffmpeg" / "bin") + os.pathsep + os.environ["PATH"]
    ensure_dependencies()
    smoke = 'import studio, sounddevice; studio.E.exe("ffmpeg")'
    if m["sequence"] >= 6:
        smoke += '; __import__("mastering").exe("ffprobe")'
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            smoke,
        ],
        cwd=stage,
        check=True,
    )
    if m["sequence"] >= 7:
        U.smoke_application(stage, source)
    backup = U.apply(source, stage)
    print(m["version"] + " installed. Backup:", backup)
    print("Open Stem Studio normally. To undo, use Settings > Restore backup.")


if __name__ == "__main__":
    main()
