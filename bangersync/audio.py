"""WAV file I/O and microphone capture.

WAV handling uses the standard library so that generating and analysing test
signals needs nothing but NumPy.  Live recording additionally needs
``sounddevice`` (PortAudio); it is imported lazily so the offline workflow --
record on a phone, analyse on a laptop -- works without it installed.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


class AudioError(RuntimeError):
    """Audio could not be read, written, or captured."""


def write_wav(path: Path, samples: np.ndarray, sr: int, stereo: bool = True) -> None:
    """Write float samples in ``[-1, 1]`` as a 16-bit PCM WAV.

    The test signal is written as dual mono by default: some AirPlay senders and
    Bluetooth sinks treat a mono stream differently from a stereo one, and the
    measurement should exercise the same path music will.
    """
    data = np.asarray(samples, dtype=np.float64)
    peak = float(np.max(np.abs(data))) if data.size else 0.0
    if peak > 1.0:
        data = data / peak

    pcm = np.clip(data * 32767.0, -32768, 32767).astype("<i2")
    if stereo and pcm.ndim == 1:
        pcm = np.repeat(pcm[:, None], 2, axis=1)
    channels = 1 if pcm.ndim == 1 else pcm.shape[1]

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(pcm.tobytes())


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Read a WAV file as mono float samples in ``[-1, 1]``, plus its rate."""
    try:
        with wave.open(str(path), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            sr = handle.getframerate()
            raw = handle.readframes(handle.getnframes())
    except (wave.Error, FileNotFoundError, OSError) as exc:
        raise AudioError(f"cannot read {path}: {exc}") from exc

    if width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    elif width == 3:
        # 24-bit packed: widen each 3-byte frame to 4 bytes, sign-extending.
        trimmed = np.frombuffer(raw, dtype=np.uint8)
        usable = (trimmed.size // 3) * 3
        triples = trimmed[:usable].reshape(-1, 3)
        widened = np.zeros((triples.shape[0], 4), dtype=np.uint8)
        widened[:, 1:] = triples
        data = widened.view("<i4").ravel().astype(np.float64) / 2147483648.0
    elif width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    else:
        raise AudioError(f"unsupported sample width: {width * 8}-bit")

    if channels > 1:
        usable = (data.size // channels) * channels
        data = data[:usable].reshape(-1, channels).mean(axis=1)
    return data, sr


def record(seconds: float, sr: int, device: str | int | None = None) -> np.ndarray:
    """Capture mono audio from the default (or named) input device."""
    try:
        import sounddevice
    except Exception as exc:  # pragma: no cover - depends on host audio stack
        raise AudioError(
            "live recording needs the `sounddevice` package and PortAudio "
            "(`pip install 'bangersync[record]'`, `sudo apt install libportaudio2`).\n"
            "Alternatively record on a phone and use `bangersync analyze FILE.wav`."
        ) from exc

    try:
        frames = int(round(seconds * sr))
        captured = sounddevice.rec(
            frames, samplerate=sr, channels=1, dtype="float64", device=device
        )
        sounddevice.wait()
    except Exception as exc:  # pragma: no cover - depends on host audio stack
        raise AudioError(f"recording failed: {exc}") from exc
    return np.asarray(captured).reshape(-1)


def clipping_fraction(samples: np.ndarray) -> float:
    """Fraction of samples at or beyond full scale.

    A clipped recording flattens the sweep peaks the matched filter depends on,
    so this is worth surfacing before a confusing measurement is reported.
    """
    data = np.asarray(samples)
    if data.size == 0:
        return 0.0
    return float(np.mean(np.abs(data) >= 0.999))
