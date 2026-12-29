import asyncio
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Tuple

import edge_tts

from engine.config import get_channel_cfg

# Permanent fallback voice chains per language to eliminate edge-tts WS 1006 / voice hiccups
FALLBACK_VOICES: Dict[str, List[str]] = {
    "en": ["en-US-ChristopherNeural", "en-US-GuyNeural", "en-US-EricNeural"],
    "es": ["es-MX-JorgeNeural", "es-US-AlonsoNeural", "es-ES-AlvaroNeural"],
    "de": ["de-DE-ConradNeural", "de-DE-KillianNeural"],
    "fr": ["fr-FR-HenriNeural", "fr-FR-RemyMultilingualNeural"],
    "pt": ["pt-BR-AntonioNeural", "pt-BR-FabioNeural"],
    "ja": ["ja-JP-KeitaNeural", "ja-JP-DaichiNeural"],
    "ko": ["ko-KR-InJoonNeural", "ko-KR-BongJinNeural"],
}


def _clean_tts_text(text: str) -> str:
    """Strip stray markdown, control chars, or unpronounceable symbols before TTS."""
    t = re.sub(r"[*_`#~<>]", "", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def probe_duration(path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    out = subprocess.check_output(cmd, text=True).strip()
    return float(out) if out else 0.0


async def _synthesize_one(text: str, voice: str, rate: str, out_mp3: Path) -> List[Dict]:
    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    word_boundaries: List[Dict] = []
    with open(out_mp3, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                word_boundaries.append(
                    {
                        "text": chunk.get("text", ""),
                        "offset_s": chunk.get("offset", 0) / 10_000_000.0,
                        "duration_s": chunk.get("duration", 0) / 10_000_000.0,
                    }
                )
    if not out_mp3.exists() or out_mp3.stat().st_size < 1000:
        raise RuntimeError(f"Empty audio produced by {voice}")
    return word_boundaries


def _synthesize_with_retry(text: str, lang: str, primary_voice: str, rate: str, out_mp3: Path) -> Tuple[List[Dict], str]:
    voices = [primary_voice]
    for fv in FALLBACK_VOICES.get(lang, []):
        if fv not in voices:
            voices.append(fv)

    clean_text = _clean_tts_text(text)
    last_err: Exception | None = None
    for voice in voices:
        for attempt in range(3):
            try:
                boundaries = asyncio.run(_synthesize_one(clean_text, voice, rate, out_mp3))
                return boundaries, voice
            except Exception as exc:
                last_err = exc
                if out_mp3.exists():
                    out_mp3.unlink(missing_ok=True)
                time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"TTS failed for {lang} across {voices}. Last error: {last_err}")


def synthesize_scenes_voice(
    scenes: List[Dict],
    lang: str,
    work_dir: Path,
    rate_override: str = "",
) -> Tuple[List[Dict], float]:
    """Synthesize each scene with edge-tts using retries + fallback voice chains."""
    cfg = get_channel_cfg(lang)
    voice = cfg["voice"]
    rate = rate_override or cfg.get("voice_rate", "+0%")
    work_dir.mkdir(parents=True, exist_ok=True)

    enriched: List[Dict] = []
    total_dur = 0.0
    used_voice = voice
    for idx, sc in enumerate(scenes):
        text = (sc.get("narration") or "").strip()
        if not text:
            continue
        out_mp3 = work_dir / f"scene_{idx:03d}.mp3"
        boundaries, used_voice = _synthesize_with_retry(text, lang, voice, rate, out_mp3)
        dur = max(1.2, probe_duration(out_mp3))
        enriched.append(
            {
                **sc,
                "index": idx,
                "audio_path": str(out_mp3),
                "duration": dur,
                "word_timings": boundaries,
            }
        )
        total_dur += dur

    with open(work_dir / "voice_meta.json", "w", encoding="utf-8") as f:
        json.dump({"lang": lang, "voice": used_voice, "total_duration": total_dur}, f, indent=2)
    return enriched, total_dur


def apply_light_atempo(audio_path: Path, out_path: Path, factor: float) -> float:
    """Apply subtle ffmpeg atempo (clamped 0.88 to 1.25) and return new duration."""
    clamped = max(0.88, min(1.25, factor))
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(audio_path),
        "-filter:a",
        f"atempo={clamped:.4f}",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return probe_duration(out_path)
