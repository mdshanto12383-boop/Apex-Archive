"""Generate clean, music-free natural ambient SFX WAV files for Apex Archive:
wind, rain, ocean, space, whoosh.
"""
import wave
from pathlib import Path
import numpy as np

SAMPLE_RATE = 44100


def _write_wav(path: Path, samples: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = np.max(np.abs(samples)) or 1.0
    norm = (samples / peak * 0.65).astype(np.float32)
    pcm = (norm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _lowpass(x: np.ndarray, alpha: float) -> np.ndarray:
    y = np.empty_like(x)
    y[0] = x[0]
    for i in range(1, len(x)):
        y[i] = y[i - 1] + alpha * (x[i] - y[i - 1])
    return y


def generate_all(base_dir: Path = Path("sfx")) -> None:
    rng = np.random.default_rng(42)

    # Wind (16s low airy rumble)
    n = SAMPLE_RATE * 16
    t = np.linspace(0, 16, n, endpoint=False)
    wind = _lowpass(rng.normal(0, 1, n), 0.015) * (0.65 + 0.35 * np.sin(2 * np.pi * 0.14 * t))
    _write_wav(base_dir / "wind" / "dark_wind.wav", wind)

    # Rain (16s soft pink-ish hiss)
    rain = _lowpass(rng.normal(0, 1, n), 0.18) - _lowpass(rng.normal(0, 1, n), 0.02) * 0.35
    _write_wav(base_dir / "rain" / "soft_rain.wav", rain)

    # Ocean (16s slow rolling waves)
    ocean = _lowpass(rng.normal(0, 1, n), 0.03) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.11 * t) ** 2)
    _write_wav(base_dir / "ocean" / "deep_ocean.wav", ocean)

    # Space (16s deep sub-cosmic air)
    space = (
        _lowpass(rng.normal(0, 1, n), 0.006) * 0.8
        + 0.12 * np.sin(2 * np.pi * 48 * t) * (0.7 + 0.3 * np.sin(2 * np.pi * 0.07 * t))
    )
    _write_wav(base_dir / "space" / "deep_space.wav", space)

    # Whoosh (0.8s cinematic transition)
    wn = int(SAMPLE_RATE * 0.8)
    wt = np.linspace(0, 1, wn, endpoint=False)
    env = np.sin(np.pi * wt) ** 2
    whoosh = _lowpass(rng.normal(0, 1, wn), 0.09) * env
    _write_wav(base_dir / "whoosh" / "scene_whoosh.wav", whoosh)
    print("Generated all 5 Apex Archive SFX packs.")


if __name__ == "__main__":
    generate_all()
