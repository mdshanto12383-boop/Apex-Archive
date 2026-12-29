import subprocess
from pathlib import Path
from typing import List, Optional

from engine.config import SFX_DIR


def _pick_sfx(category: str) -> Optional[Path]:
    folder = SFX_DIR / category
    if not folder.exists():
        return None
    wavs = sorted(folder.glob("*.wav"))
    return wavs[0] if wavs else None


def build_mixed_audio(
    scene_audio_paths: List[Path],
    scene_durations: List[float],
    sfx_mood: str,
    out_wav: Path,
    total_duration: float,
    work_dir: Path,
) -> Path:
    """Clean, music-free studio documentary audio mix:
    - Crisp voiceover (80Hz high-pass + gentle broadcast compression)
    - Ultra-subtle, warm low-passed ambient bed (NO static/hiss noise!)
    - Soft cinematic transition whoosh
    - Normalized to -14 LUFS / -1.5 dBTP
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    concat_list = work_dir / "voice_concat.txt"
    with open(concat_list, "w", encoding="utf-8") as f:
        for p in scene_audio_paths:
            safe = str(p.resolve()).replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{safe}'\n")

    voice_merged = work_dir / "voice_merged.wav"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-ar", "48000", "-ac", "2", str(voice_merged),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    ambient_sfx = _pick_sfx(sfx_mood) or _pick_sfx("space") or _pick_sfx("wind")
    whoosh_sfx = _pick_sfx("whoosh")

    inputs = ["-i", str(voice_merged)]
    # Clean broadcast voice clarity chain (removes low rumble, levels dynamics)
    filter_parts = [
        "[0:a]highpass=f=80,acompressor=threshold=-18dB:ratio=2.5:attack=10:release=120:makeup=1.5,volume=1.0[voice]"
    ]
    mix_labels = ["[voice]"]
    next_idx = 1

    # Ultra-subtle warm ambient bed (~ -32 dB, low-passed below 300 Hz so ZERO hiss/noise)
    if ambient_sfx:
        inputs += ["-stream_loop", "-1", "-i", str(ambient_sfx)]
        fade_out_st = max(0.0, total_duration - 1.8)
        filter_parts.append(
            f"[{next_idx}:a]atrim=0:{total_duration:.2f},"
            f"lowpass=f=300,volume=0.025,"
            f"afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out_st:.2f}:d=1.8[amb]"
        )
        mix_labels.append("[amb]")
        next_idx += 1

    # Soft, muted low-passed whoosh on scene transitions (gentle accent, never harsh)
    if whoosh_sfx and len(scene_durations) > 1:
        t_cursor = 0.0
        delays_ms: List[int] = []
        for dur in scene_durations[:-1]:
            t_cursor += dur
            if t_cursor < total_duration - 0.6:
                delays_ms.append(int(max(0, (t_cursor - 0.15) * 1000)))
        delays_ms = delays_ms[:16]
        if delays_ms:
            inputs += ["-i", str(whoosh_sfx)]
            w_idx = next_idx
            next_idx += 1
            split_labels = [f"[ws{i}]" for i in range(len(delays_ms))]
            filter_parts.append(f"[{w_idx}:a]asplit={len(delays_ms)}{''.join(split_labels)}")
            for i, d_ms in enumerate(delays_ms):
                filter_parts.append(
                    f"[ws{i}]lowpass=f=900,volume=0.045,adelay={d_ms}|{d_ms}[wd{i}]"
                )
                mix_labels.append(f"[wd{i}]")

    mix_count = len(mix_labels)
    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={mix_count}:duration=first:dropout_transition=2:normalize=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
    )

    cmd = [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[aout]",
        "-ar", "48000", "-ac", "2",
        "-t", f"{total_duration:.2f}",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out_wav
