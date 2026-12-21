"""Run installed Demucs 4.0.1 with unscaled floating-point WAV output.

The 4.0.1 CLI accepts only rescale/clamp; both can change levels independently
between sections. Its main function uses the module's save_audio callback.
Keep the installed package untouched and write raw estimates to FLOAT WAVs.
"""

import numpy as np
import soundfile as sf


def save_float(wav, path, samplerate, **kwargs):
    if not str(path).lower().endswith(".wav") or not kwargs.get("as_float"):
        raise ValueError("Stem Studio requires float WAV outputs")
    audio = wav.detach().cpu().numpy().T
    if not np.isfinite(audio).all():
        raise RuntimeError("Demucs generated non-finite audio; cannot save section")
    sf.write(str(path), audio, samplerate, subtype="FLOAT")


def main():
    from demucs import separate

    separate.save_audio = save_float
    separate.main()


if __name__ == "__main__":
    main()
